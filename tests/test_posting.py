"""Exercise Python transaction and mapping contracts with recording mock cursors.

These checks cannot prove SQL Server lock, constraint, or rollback behavior.
"""

from decimal import Decimal
from unittest.mock import MagicMock, patch
from types import SimpleNamespace

from invoice_app import inventory_lookup, invoice_posting as posting
from invoice_app.database import DatabaseSettings, connect
from invoice_app.inventory_service import generate_internal_sku
from invoice_app.invoice_models import InvoiceApproval
from invoice_app.source_validation import validate_source_file
from tests.helpers import OfflineTestCase, SOURCE_TEXT, field, proposal, reading


class PostingTests(OfflineTestCase):
    def setUp(self):
        super().setUp()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.cursor.__iter__.side_effect = lambda: iter(self.cursor.fetchall())
        self.cursor.rowcount = 1
        self.cursor.fetchone.side_effect = [(10,), (5, None), (5, None)]
        self.catalog_rows = [(5, "EXISTING-5", "PEN-1")]
        self.barcode_rows = []
        self.duplicate_rows = []
        self.cursor.fetchall.side_effect = self.rows
        self.connect = self.enterContext(patch("invoice_app.invoice_posting.connect", return_value=self.connection))
        self.source_check = self.enterContext(patch("invoice_app.invoice_posting.validate_source_file", return_value=[]))
        self.draft_lock = self.enterContext(patch.object(posting, "lock_pending", return_value=SimpleNamespace(
            original_name="fictional.pdf",
        )))
        self.finish_draft = self.enterContext(patch.object(posting, "finish_draft"))
        self.enterContext(patch.object(posting, "terminal_path", return_value="offline/processed.pdf"))

    def post(self, draft=None, **choices):
        if "create_new_line_numbers" in choices:
            choices["create_new_line_numbers"] = tuple(choices["create_new_line_numbers"])
        return posting.post_invoice(
            draft or proposal(), original_file_name="fictional.pdf",
            stored_file_path="fictional.pdf", approval=InvoiceApproval(approved=True, **choices),
            draft_id="00000000-0000-0000-0000-000000000004", draft_version=1,
        )

    def statements(self):
        return [call.args for call in self.cursor.execute.call_args_list]

    def rows(self):
        query = self.cursor.execute.call_args.args[0]
        if "SELECT SupplierId, SupplierName" in query:
            return [(2, "Example Supplies")]
        if "SELECT InvoiceId, Status, InvoiceNumber" in query:
            return self.duplicate_rows
        if "SELECT ProductId, InternalSKU, Barcode" in query:
            return [(row[0], row[1], None) for row in self.catalog_rows] + self.barcode_rows
        if "SELECT p.ProductId, p.InternalSKU" in query:
            return self.catalog_rows
        return []

    def test_validation_and_source_failures_happen_before_connection(self):
        draft = proposal()
        draft.items[0].quantity = field("0")
        with self.assertRaises(posting.InvoicePostingError):
            self.post(draft)
        self.connect.assert_not_called()
        self.source_check.return_value = ["source is uncertain"]
        with self.assertRaisesRegex(posting.InvoicePostingError, "source is uncertain"):
            self.post()
        self.connect.assert_not_called()

    def test_success_commits_lines_stock_cost_and_mapping_provenance_together(self):
        result = self.post(create_new_line_numbers=[])
        self.assertEqual((result.status, result.invoice_id, result.line_count), ("Processed", 10, 1))
        statements = self.statements()
        duplicate_query = next(args for args in statements if "SELECT InvoiceId, Status, InvoiceNumber" in args[0])
        self.assertIn("UPDLOCK, HOLDLOCK", duplicate_query[0])
        self.assertIn("Status = 'Processed'", duplicate_query[0])
        self.assertEqual(duplicate_query[1:], (2,))
        stock = next(args for args in statements if "SET QuantityOnHand" in args[0])
        self.assertEqual(stock[1:], (Decimal("3"), Decimal("0.10"), 5))
        self.assertIsInstance(stock[1], Decimal)
        self.assertIsInstance(stock[2], Decimal)
        mapping = next(args for args in statements if "INSERT INTO dbo.SupplierProductCodes" in args[0])
        self.assertIn("SourceInvoiceId", mapping[0])
        self.assertEqual(mapping[1:], (2, 5, "PEN-1", 10))
        self.assertTrue(any("INSERT INTO dbo.InvoiceLines" in args[0] for args in statements))
        self.assertIn("SET Status = 'Processed'", statements[-1][0])
        self.assertTrue(all("SellingPrice" not in args[0] for args in statements))
        self.connection.commit.assert_called_once_with()
        self.finish_draft.assert_called_once()
        self.connection.rollback.assert_not_called()
        self.connection.close.assert_called_once_with()
        self.assertEqual(self.connection.mock_calls[-2][0], "commit")

    def test_duplicate_is_recorded_before_any_product_or_mapping_write(self):
        self.duplicate_rows = [(7, "Processed", "inv-42")]
        self.cursor.fetchone.side_effect = [(11,)]
        result = self.post()
        self.assertEqual((result.status, result.duplicate_of_invoice_id, result.line_count), ("Duplicate", 7, 0))
        statements = self.statements()
        self.assertIn("'Duplicate'", statements[-1][0])
        self.assertEqual(statements[-1][-1], 7)
        for args in statements:
            if args[0].startswith(("INSERT", "UPDATE", "DELETE")):
                self.assertNotIn("dbo.Products", args[0])
                self.assertNotIn("dbo.InvoiceLines", args[0])
                self.assertNotIn("dbo.SupplierProductCodes", args[0])
        self.connection.commit.assert_called_once()
        self.connection.rollback.assert_not_called()
        self.connection.close.assert_called_once()

    def test_missing_or_false_approval_blocks_before_source_or_sql(self):
        for approval in (None, InvoiceApproval(), InvoiceApproval(approved=1)):
            with self.subTest(approval=approval), self.assertRaisesRegex(posting.InvoicePostingError, "approval"):
                posting.post_invoice(proposal(), original_file_name="fictional.pdf",
                                     stored_file_path="fictional.pdf", approval=approval)
        self.source_check.assert_not_called()
        self.connect.assert_not_called()

    def test_conflicting_unknown_or_malformed_reviewer_decisions_block_before_sql(self):
        for choices in (
            {"selected_products": {1: 5}, "create_new_line_numbers": (1,)},
            {"selected_products": {2: 5}}, {"selected_products": {1: True}},
            {"create_new_line_numbers": (1, 1)}, {"create_new_line_numbers": (True,)},
        ):
            with self.subTest(choices=choices), self.assertRaises(posting.InvoicePostingError):
                self.post(**choices)
        self.source_check.assert_not_called()
        self.connect.assert_not_called()

    def test_model_match_id_does_not_authorize_implicit_product_creation(self):
        draft = proposal()
        draft.items[0].matched_product_id = "5"
        draft.items[0].match_type = "exact_name"
        self.catalog_rows = []
        with self.assertRaisesRegex(posting.InvoicePostingError, "approve creating"):
            self.post(draft)
        self.assertFalse(any("INSERT INTO dbo.Products" in args[0] or "SET QuantityOnHand" in args[0]
                             for args in self.statements()))
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once()

    def test_actual_source_gate_blocks_incomplete_or_unsupported_rows_before_sql(self):
        self.source_check.side_effect = validate_source_file
        for text in (
            SOURCE_TEXT.replace("Subtotal", "INK-2 Black Ink 2 1.00 2.00\nSubtotal"),
            SOURCE_TEXT.replace("3 0.10 0.30", "3 0,10 0,30"),
            SOURCE_TEXT.replace("PEN-1 Blue Pen 3 0.10 0.30", ""),
        ):
            with self.subTest(text=text), patch(
                "invoice_app.source_validation.read_invoice", return_value=reading(text),
            ), patch("invoice_app.source_validation.source_file_hash", return_value="unchanged"), \
                    self.assertRaises(posting.InvoicePostingError):
                self.post()
        self.connect.assert_not_called()

    def test_explicit_creation_posts_with_unique_sku_and_provenance(self):
        self.catalog_rows = []
        self.cursor.fetchone.side_effect = [(10,), (12,)]
        with patch("invoice_app.invoice_posting.generate_internal_sku", return_value="NEW-000001") as sku:
            result = self.post(create_new_line_numbers=(1,))
        sku.assert_called_once_with(self.connection)
        self.assertEqual(result.created_internal_skus, ("NEW-000001",))
        self.assertTrue(any("SourceInvoiceId" in args[0] and args[1:5] == (2, 12, "PEN-1", 10)
                            for args in self.statements()))
        self.connection.commit.assert_called_once()

    def test_identifier_conflict_rolls_back_at_final_boundary(self):
        draft = proposal()
        draft.items[0].barcode = field("4006381333931")
        self.catalog_rows = [(5, "A", "PEN-1")]
        self.barcode_rows = [(6, "B", "4006381333931")]
        with self.assertRaisesRegex(posting.InvoicePostingError, "conflicting supplier SKU/barcode"):
            self.post(draft, selected_products={1: 5})
        self.assertFalse(any("SET QuantityOnHand" in args[0] for args in self.statements()))
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()

    def test_later_line_failure_rolls_back_including_earlier_mapping(self):
        draft = proposal()
        draft.items.append(draft.items[0].model_copy(deep=True, update={"line_number": 2}))
        draft.subtotal, draft.total = field("0.60"), field("0.62")
        line_inserts = 0

        def execute(query, *parameters):
            nonlocal line_inserts
            if "INSERT INTO dbo.InvoiceLines" in query:
                line_inserts += 1
                if line_inserts == 2:
                    raise RuntimeError("forced second-line failure")
            return self.cursor

        self.cursor.execute.side_effect = execute
        with self.assertRaisesRegex(posting.InvoicePostingError, "confirmed result"):
            self.post(draft)
        self.assertEqual(line_inserts, 2)
        self.assertTrue(any("INSERT INTO dbo.SupplierProductCodes" in args[0] for args in self.statements()))
        self.assertFalse(any("SET Status = 'Processed'" in args[0] for args in self.statements()))
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once()
        self.connection.close.assert_called_once()

    def test_commit_failure_rolls_back_and_closes(self):
        self.connection.commit.side_effect = RuntimeError("forced commit failure")
        with self.assertRaises(posting.InvoicePostingError):
            self.post()
        self.connection.rollback.assert_called_once()
        self.connection.close.assert_called_once()

    def test_inactive_product_update_rolls_back_before_lines_and_mapping(self):
        self.cursor.rowcount = 0
        with self.assertRaisesRegex(posting.InvoicePostingError, "could not be updated"):
            self.post()
        self.assertFalse(any("INSERT INTO dbo.InvoiceLines" in args[0] for args in self.statements()))
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once()


class MatchingTests(OfflineTestCase):
    def setUp(self):
        super().setUp()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.cursor.__iter__.side_effect = lambda: iter(self.cursor.fetchall())
        self.cursor.rowcount = 1
        self.cursor.fetchone.return_value = (8, None)

    def resolve(self, item=None, **choices):
        return posting._resolve_product(
            self.cursor, self.connection, supplier_id=2,
            item=item or proposal().items[0], **choices,
        )

    def test_identifier_match_precedes_exact_name(self):
        self.cursor.fetchall.return_value = [(5, "EXISTING-5", "PEN-1")]
        self.assertEqual(self.resolve(create_new=False), (5, None))
        self.assertEqual(self.cursor.fetchall.call_count, 1)

    def test_conflicting_identifiers_and_reviewer_override_are_blocked(self):
        item = proposal().items[0]
        item.barcode = field("4006381333931")
        self.cursor.fetchall.side_effect = [[(5, "A", "PEN-1")], [(6, "B", "4006381333931")]]
        with self.assertRaisesRegex(posting.InvoicePostingError, "conflicting supplier SKU/barcode"):
            self.resolve(item)
        self.cursor.fetchall.side_effect = None
        self.cursor.fetchall.return_value = [(5, "A", "PEN-1")]
        with self.assertRaisesRegex(posting.InvoicePostingError, "selection conflicts"):
            self.resolve(selected_product_id=6)

    def test_reviewer_selection_is_rechecked_for_active_product(self):
        self.cursor.fetchall.return_value = []
        self.cursor.fetchone.return_value = None
        with self.assertRaisesRegex(posting.InvoicePostingError, "no longer active"):
            self.resolve(selected_product_id=8)
        self.cursor.fetchone.return_value = (8, None)
        self.assertEqual(self.resolve(selected_product_id=8), (8, None))

    def test_exact_normalized_name_and_ambiguous_matches(self):
        self.cursor.fetchall.side_effect = [[], [(8, "A", "BLUE-pen"), (9, "B", "Black Pen")]]
        self.assertEqual(self.resolve(create_new=False), (8, None))
        self.cursor.fetchall.side_effect = [[], [(8, "A", "Blue Pen"), (9, "B", "BLUE PEN")]]
        with self.assertRaisesRegex(posting.InvoicePostingError, "more than one exact"):
            self.resolve()

    def test_only_explicit_new_product_choice_allows_creation(self):
        self.cursor.fetchall.return_value = []
        for choice in (False, None, 1):
            with self.subTest(choice=choice), self.assertRaisesRegex(posting.InvoicePostingError, "approve creating"):
                self.resolve(create_new=choice)
        for choice in (True,):
            with self.subTest(choice=choice), patch(
                "invoice_app.invoice_posting.generate_internal_sku", return_value="NEW-000001",
            ):
                self.cursor.fetchone.return_value = (12,)
                self.assertEqual(self.resolve(create_new=choice), (12, "NEW-000001"))
                sql, *parameters = self.cursor.execute.call_args.args
                self.assertIn("INSERT INTO dbo.Products", sql)
                self.assertNotIn("SellingPrice", sql)
                self.assertEqual(parameters, ["NEW-000001", "Blue Pen", None])

    def test_automatic_name_match_cannot_ignore_conflicting_barcode(self):
        item = proposal().items[0]
        item.barcode = field("4006381333931")
        self.cursor.fetchall.side_effect = [[], [], [(8, "A", "Blue Pen")]]
        self.cursor.fetchone.return_value = (8, "another-barcode")
        with self.assertRaisesRegex(posting.InvoicePostingError, "different barcode"):
            self.resolve(item)

    def test_automatic_match_does_not_add_a_new_barcode_write(self):
        item = proposal().items[0]
        item.barcode = field("4006381333931")
        self.cursor.fetchall.side_effect = [[(8, "A", "PEN-1")], []]
        self.assertEqual(self.resolve(item), (8, None))
        self.assertFalse(any("UPDATE" in call.args[0] for call in self.cursor.execute.call_args_list))

    def test_inactive_exact_identifier_cannot_fall_back_or_create(self):
        self.cursor.fetchall.return_value = [(5, "A", "PEN-1")]
        self.cursor.fetchone.return_value = None
        with self.assertRaisesRegex(posting.InvoicePostingError, "no longer active"):
            self.resolve()
        self.assertEqual(self.cursor.fetchall.call_count, 1)

    def test_new_product_cannot_replace_existing_identifier_or_name(self):
        for rows in ([[(5, "A", "PEN-1")]], [[], [(8, "A", "Blue Pen")]]):
            with self.subTest(rows=rows):
                self.cursor.fetchall.side_effect = rows
                with self.assertRaisesRegex(posting.InvoicePostingError, "already has an exact"):
                    self.resolve(create_new=True)

    def test_barcode_assignment_rejects_conflicting_catalog_barcode(self):
        self.cursor.fetchone.return_value = (8, "existing-barcode")
        with self.assertRaisesRegex(posting.InvoicePostingError, "different barcode"):
            posting._set_barcode_if_empty(self.cursor, 8, "new-barcode", 1)

    def test_generated_sku_skips_collision_and_bounds_retries(self):
        self.cursor.fetchone.side_effect = [(1,), (2,)]
        self.cursor.fetchall.side_effect = [[(5, "new-000001")], []]
        self.assertEqual(generate_internal_sku(self.connection), "NEW-000002")
        self.cursor.fetchone.side_effect = [(3,)] * 10
        self.cursor.fetchall.side_effect = None
        self.cursor.fetchall.return_value = [(5, "new-000003")]
        with self.assertRaisesRegex(RuntimeError, "after ten attempts"):
            generate_internal_sku(self.connection)
        self.cursor.fetchone.side_effect = [(1000000,)]
        with self.assertRaisesRegex(RuntimeError, "No internal"):
            generate_internal_sku(self.connection)

    def test_duplicate_lookup_parameters_and_processed_only_filter(self):
        self.connection.__enter__.return_value = self.connection
        self.cursor.fetchall.return_value = [(7, 2, "INV-42", "Processed", None)]
        with patch("invoice_app.inventory_lookup.connect", return_value=self.connection):
            result = inventory_lookup.check_duplicate(2, "inv-42", exclude_invoice_id=10)
        sql, parameters = self.cursor.execute.call_args.args
        self.assertEqual(parameters, [2, 10])
        self.assertIn("Status = 'Processed'", sql)
        self.assertIn("InvoiceId <> ?", sql)
        self.assertTrue(result["is_duplicate"])
        self.assertEqual(result["existing_invoice"]["invoice_id"], 7)
        self.cursor.fetchall.return_value = []
        with patch("invoice_app.inventory_lookup.connect", return_value=self.connection):
            result = inventory_lookup.check_duplicate(2, "x'; DROP TABLE dbo.Products;--")
        sql, parameters = self.cursor.execute.call_args.args
        self.assertNotIn("DROP TABLE", sql)
        self.assertEqual(parameters, [2])  # Text is compared in Python, never SQL.
        self.assertFalse(result["is_duplicate"])


class ConnectionContractTests(OfflineTestCase):
    def test_posting_connections_default_to_manual_commit(self):
        settings = DatabaseSettings(
            server="offline", database="OfflineOnly", driver="ODBC Driver 18 for SQL Server",
            auth="windows", trust_server_certificate=True,
        )
        with patch("pyodbc.connect") as odbc:
            connect(settings)
        odbc.assert_called_once_with(settings.connection_string(), timeout=10, autocommit=False)


class LocalStorageContracts(OfflineTestCase):
    """Disposable local adapters, with fictional proposals and no OCR/API calls.

    These checks are authored but must only be run after explicit authorization.
    Source corroboration is replaced here; passing would not verify extraction.
    """

    def make_store(self, kind, root):
        from contextlib import closing
        from invoice_app.storage.sql_store import SQLiteStore, open_sqlite, initialize_sqlite
        from invoice_app.storage.file_store import FileStore, export_state, replace_state
        path = root / {"sqlite": "inventory.sqlite3", "json": "inventory.json", "excel": "inventory.xlsx"}[kind]
        if kind == "sqlite":
            path.touch(exist_ok=False)
            with closing(open_sqlite(path)) as raw:
                initialize_sqlite(raw)
            return SQLiteStore(path)
        with closing(open_sqlite()) as raw:
            initialize_sqlite(raw)
            replace_state(path, kind, export_state(raw), raw, None)
        return FileStore(kind, path)

    def saved_review(self, store, root, invoice, *, new_lines=()):
        from uuid import uuid4
        from invoice_app import review_drafts as drafts
        from invoice_app.invoice_agent import AgentRun
        source = root / "inbox" / (uuid4().hex + ".pdf")
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(b"Fictional fixture bytes, not an extracted invoice")
        run = AgentRun(invoice, "fictional-fixture", (), ())
        saved = drafts.create_draft(source, source.name, agent_run=run, settings=store)
        return drafts.save_draft(saved.draft_id, saved.version, reading=reading(), agent_run=run,
                                 new_product_lines=new_lines, settings=store)

    def test_each_local_source_posts_once_recovers_and_rolls_back_a_late_line_failure(self):
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from invoice_app import review_drafts as drafts
        from invoice_app.inventory_views import load_invoice_details
        for kind in ("sqlite", "json", "excel"):
            with self.subTest(source=kind), TemporaryDirectory() as directory, \
                    patch.object(drafts, "DATA_DIR", Path(directory)), \
                    patch.object(posting, "validate_source_file", return_value=[]):
                root = Path(directory)
                store = self.make_store(kind, root)
                first = proposal()
                first.items[0].barcode = field("00Ab- C")
                saved = self.saved_review(store, root, first, new_lines=(1,))
                result = store.post(first, original_file_name="fixture.pdf", stored_file_path=saved.source_path,
                                    approval=InvoiceApproval(approved=True, create_new_line_numbers=(1,)),
                                    draft_id=saved.draft_id, draft_version=saved.version)
                self.assertEqual((result.status, result.created_internal_skus), ("Processed", ("NEW-000001",)))
                self.assertEqual(store.reconcile(saved.draft_id), ())
                self.assertEqual(store.reconcile(saved.draft_id), ())
                self.assertTrue(store.load_draft(saved.draft_id).file_ready)
                self.assertIsNotNone(store.load_draft(saved.draft_id).agent_run_id)
                self.assertEqual(Decimal(store.inventory()[0]["On hand"]), Decimal("3"))
                self.assertEqual(Decimal(store.inventory()[0]["Purchase cost (JOD)"]), Decimal("0.10"))
                self.assertEqual(store.inventory()[0]["Barcode"], "00Ab- C")
                self.assertEqual(len(load_invoice_details(result.invoice_id, settings=store)[0]), 1)
                self.assertEqual(store.catalog(proposal()).match_results[1].status, "matched")

                folded = first.model_copy(deep=True)
                folded.invoice_number = field("inv-42")
                folded.items[0].supplier_sku = field("pen-1")
                folded.items[0].barcode = field("00aB- c")
                self.assertEqual(store.catalog(folded).match_results[1].product.product_id, 1)
                duplicate = self.saved_review(store, root, folded)
                outcome = store.post(folded, original_file_name="duplicate.pdf", stored_file_path=duplicate.source_path,
                                     approval=InvoiceApproval(approved=True), draft_id=duplicate.draft_id,
                                     draft_version=duplicate.version)
                self.assertEqual((outcome.status, outcome.duplicate_of_invoice_id), ("Duplicate", result.invoice_id))
                self.assertEqual(Decimal(store.inventory()[0]["On hand"]), Decimal("3"))
                self.assertEqual(store.history()[0]["Invoice number"], "inv-42")
                self.assertEqual(store.inventory()[0]["Barcode"], "00Ab- C")

                with closing(store.connect()) as connection:
                    connection.cursor().execute("UPDATE dbo.Products SET SellingPrice = ? WHERE ProductId = 1", "9.5000")
                    connection.commit()
                invoice = proposal()
                invoice.invoice_number = field("INV-43")
                saved = self.saved_review(store, root, invoice)
                store.post(invoice, original_file_name="second.pdf", stored_file_path=saved.source_path,
                           approval=InvoiceApproval(approved=True), draft_id=saved.draft_id, draft_version=saved.version)
                self.assertEqual(Decimal(store.inventory()[0]["On hand"]), Decimal("6"))
                self.assertEqual(Decimal(store.inventory()[0]["Selling price (JOD)"]), Decimal("9.5000"))

                invoice.invoice_number = field("INV-44")
                invoice.items.append(invoice.items[0].model_copy(deep=True, update={
                    "line_number": 2, "product_name": field("Black Ink"), "supplier_sku": field("INK-1"),
                }))
                invoice.subtotal = invoice.tax = invoice.total = None
                saved = self.saved_review(store, root, invoice, new_lines=(2,))
                original = posting._save_supplier_mapping
                count = 0

                def fail_second(*args, **kwargs):
                    nonlocal count
                    count += 1
                    if count == 2:
                        raise RuntimeError("Deliberate second-line failure")
                    return original(*args, **kwargs)

                with patch.object(posting, "_save_supplier_mapping", side_effect=fail_second), \
                        self.assertRaises(posting.InvoicePostingError):
                    store.post(invoice, original_file_name="rollback.pdf", stored_file_path=saved.source_path,
                               approval=InvoiceApproval(approved=True, create_new_line_numbers=(2,)),
                               draft_id=saved.draft_id, draft_version=saved.version)
                self.assertEqual(len(store.inventory()), 1)
                self.assertEqual(Decimal(store.inventory()[0]["On hand"]), Decimal("6"))
                self.assertEqual(len(store.history()), 3)
                self.assertEqual(store.load_draft(saved.draft_id).status, "PendingReview")
                with closing(store.connect()) as connection:
                    cursor = connection.cursor()
                    cursor.execute("SELECT COUNT(*) FROM dbo.SupplierProductCodes")
                    self.assertEqual(cursor.fetchone()[0], 1)

                from invoice_app import invoice_quarantine
                with patch.object(invoice_quarantine, "INBOX_DIR", root / "inbox"):
                    store.quarantine(saved.source_path, original_file_name="rollback.pdf", issues=("Reviewer quarantine",),
                                     proposal=invoice, draft_id=saved.draft_id, draft_version=saved.version)
                self.assertEqual(store.reconcile(saved.draft_id), ())
                self.assertEqual(store.load_draft(saved.draft_id).status, "Quarantined")
                self.assertEqual(Decimal(store.inventory()[0]["On hand"]), Decimal("6"))

                # Copying the persisted source does not authorize its old drafts
                # to post into another path, even with the same source UUID.
                from shutil import copyfile
                from invoice_app.storage.sql_store import SQLiteStore
                from invoice_app.storage.file_store import FileStore
                copied = root / ("copied" + store.path.suffix)
                copyfile(store.path, copied)
                other = SQLiteStore(copied) if kind == "sqlite" else FileStore(kind, copied)
                with self.assertRaises(drafts.DraftError):
                    other.load_draft(saved.draft_id)

    def test_file_edit_conflict_and_failed_replace_preserve_the_saved_inventory(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from invoice_app.storage.base import StorageError
        for kind in ("json", "excel"):
            with self.subTest(source=kind), TemporaryDirectory() as directory:
                store = self.make_store(kind, Path(directory))
                before = store.path.read_bytes()
                connection = store.connect()
                try:
                    connection.cursor().execute("INSERT INTO dbo.Suppliers (SupplierName) VALUES (?)", "Fictional supplier")
                    with patch("invoice_app.storage.file_store.os.replace", side_effect=PermissionError("locked")), \
                            self.assertRaises(PermissionError):
                        connection.commit()
                    connection.rollback()
                finally:
                    connection.close()
                self.assertEqual(store.path.read_bytes(), before)
                connection = store.connect()
                try:
                    connection.cursor().execute("INSERT INTO dbo.Suppliers (SupplierName) VALUES (?)", "Fictional supplier")
                    store.path.write_bytes(before + b"external edit")
                    with self.assertRaises(StorageError):
                        connection.commit()
                    connection.rollback()
                finally:
                    connection.close()
                self.assertEqual(store.path.read_bytes(), before + b"external edit")

    def test_default_selection_and_draft_source_switch_fail_closed(self):
        import os
        from pathlib import Path
        from invoice_app import invoice_review as review
        from invoice_app.storage.base import StorageError, StorageSettings
        from invoice_app.storage.sql_store import SQLiteStore
        from tests.test_extraction_flow import review_state
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(StorageSettings.from_environment().source, "sqlite")
            os.environ["SQL_SERVER"] = "offline.invalid"
            with self.assertRaises(StorageError):
                StorageSettings.from_environment()
        source = SQLiteStore(Path("offline-original.sqlite3"))
        draft = review_state(source=source, agent_run=SimpleNamespace(proposal=proposal(), validation_issues=()))
        with patch.object(review, "get_store", return_value=SQLiteStore(Path("different.sqlite3"))):
            self.assertFalse(review.draft_posting_ready(draft, draft.agent_run))
            with self.assertRaises(review.DraftError):
                review.review_source(draft)

    def test_excel_preserves_long_evidence_and_literal_formula_text(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from invoice_app import review_drafts as drafts
        from invoice_app.document_reader import InvoiceReading, PageReading
        from invoice_app.invoice_agent import AgentRun
        with TemporaryDirectory() as directory, patch.object(drafts, "DATA_DIR", Path(directory)):
            root = Path(directory)
            store = self.make_store("excel", root)
            invoice = proposal()
            invoice.items[0].product_name = field('=HYPERLINK("https://untrusted.invalid","not executed")')
            invoice.items[0].supplier_sku = field("00123")
            saved = self.saved_review(store, root, invoice, new_lines=(1,))
            evidence = InvoiceReading([PageReading(1, "PDF text extraction", "a" * 25000),
                                       PageReading(2, "PDF text extraction", "b" * 25000)])
            saved = drafts.save_draft(saved.draft_id, saved.version, reading=evidence,
                                      agent_run=AgentRun(invoice, None, (), ()), new_product_lines=(1,), settings=store)
            restored = store.load_draft(saved.draft_id)
            actual, run, _, choices = drafts.restore_snapshot(restored.snapshot)
            self.assertEqual(actual.text, evidence.text)
            self.assertEqual(run.proposal.items[0].supplier_sku.value, "00123")
            self.assertEqual(run.proposal.items[0].product_name.value, invoice.items[0].product_name.value)
            self.assertEqual(choices, (1,))

    def test_one_identifier_policy_keeps_originals_and_rejects_collisions(self):
        from invoice_app.invoice_models import normalize_identifier
        from invoice_app.storage.base import StorageError
        from invoice_app.storage.sql_store import identifier_matches, require_unique_identifiers, validate_identifier_collisions
        self.assertEqual(normalize_identifier("00Ab-  C"), "00ab-  c")
        for different in ("0Ab-  C", "00Ab  C", "00Ab- C", "00Ab-  C "):
            self.assertNotEqual(normalize_identifier("00Ab-  C"), normalize_identifier(different))
        rows = [(1, "00Ab-  C")]
        self.assertEqual(identifier_matches(rows, 1, "00aB-  c", "SKU"), rows)
        self.assertEqual(rows[0][1], "00Ab-  C")
        with self.assertRaisesRegex(StorageError, "collision.*1.*2"):
            identifier_matches(rows + [(2, "00AB-  c")], 1, "00ab-  c", "SKU")
        require_unique_identifiers([(1, 10, "A"), (2, 11, "a")], 2, "Supplier SKU", scope=1)
        with self.assertRaisesRegex(StorageError, "collision"):
            require_unique_identifiers([(1, 10, "A"), (2, 10, "a")], 2, "Supplier SKU", scope=1)

        # Recording SQL facts exercise the same Python rule without a SQL engine.
        cursor = MagicMock()
        cursor.__iter__.side_effect = lambda: iter(cursor.fetchall())
        cursor.fetchall.side_effect = [[(2, "Example Supplies")], [(10, 2, "INV-42"), (11, 2, "inv-42")]]
        with self.assertRaisesRegex(StorageError, "Processed invoice number normalization collision"):
            validate_identifier_collisions(cursor, lock=True)
        self.assertTrue(all("UPDLOCK, HOLDLOCK" in call.args[0] for call in cursor.execute.call_args_list))
        self.assertFalse(any(call.args[0].startswith(("UPDATE", "INSERT", "DELETE")) for call in cursor.execute.call_args_list))
