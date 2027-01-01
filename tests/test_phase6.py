"""Small offline Phase 6 contracts; no SQL, OCR, model or HTTP execution."""

from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from invoice_app import database, document_reader as reader, inventory_lookup as lookup
from invoice_app import invoice_posting as posting, rag_client as rag, source_validation as source
from invoice_app.invoice_models import InvoiceApproval
from tests.helpers import OfflineTestCase, field, proposal, reading


class NameBatchTests(OfflineTestCase):
    def test_batch_matches_individual_policy_with_one_scan_and_no_catalog_copy(self):
        rows = [
            (5, "A", "Blue Pen", None, 3, 1, 2),
            (6, "B", "ＢＬＵＥ-pen", None, 4, 1, 2),
            (7, "C", "Black Ink", None, 5, 1, 2),
            (8, "D", "Unrelated", None, 0, 1, 2),
        ]
        connection = MagicMock()
        connection.__enter__.return_value = connection
        cursor = connection.cursor.return_value
        cursor.__iter__.side_effect = lambda: iter(rows)
        names = ["BLUE / Pen", "Black Ink", "Unmatched"]
        with patch.object(lookup, "connect", return_value=connection):
            individual = {lookup.normalize_product_name(name): lookup.find_product_by_exact_name(name)
                          for name in names}
            before = cursor.execute.call_count
            cursor.execute.reset_mock()
            batch = lookup.find_products_by_exact_names(names)
            after = cursor.execute.call_count
            self.assertEqual((before, after), (3, 1))
            self.assertEqual(batch, individual)
            self.assertEqual([p["product_id"] for p in batch["blue pen"]], [5, 6])
            self.assertEqual(batch["unmatched"], [])
            cursor.fetchall.assert_not_called()
            cursor.execute.reset_mock()
            self.assertEqual(lookup.find_product_by_exact_name("!!!"), [])
            cursor.execute.assert_not_called()
            # Explicit refresh is a new read, including updated stock display.
            rows[0] = (*rows[0][:4], 99, 1, 2)
            self.assertEqual(lookup.find_products_by_exact_names(names)["blue pen"][0]["quantity_on_hand"], "99")

    def test_workbench_batch_failure_blocks_every_fallback_and_preserves_code_precedence(self):
        draft = proposal()
        draft.items.append(draft.items[0].model_copy(deep=True, update={"line_number": 2}))
        draft.items[1].supplier_sku = field(None)
        product = {"product_id": 5, "internal_sku": "A", "product_name": "Blue Pen"}
        with patch.object(lookup, "find_supplier", autospec=True, return_value=[{"supplier_id": 2}]), \
                patch.object(lookup, "check_duplicate", autospec=True, return_value={"is_duplicate": False}), \
                patch.object(lookup, "find_supplier_product_code", autospec=True, return_value=[product]), \
                patch.object(lookup, "find_products_by_exact_names", autospec=True, side_effect=RuntimeError("offline failure")) as batch:
            result = lookup.check_invoice_catalog(draft)
        self.assertEqual(result.match_results[1].status, "matched")
        self.assertEqual(result.match_results[2].status, "lookup_error")
        batch.assert_called_once_with(["Blue Pen"], settings=None)

    def post_lines(self, names, catalog, *, create=()):
        draft = proposal()
        draft.items = [draft.items[0].model_copy(deep=True, update={
            "line_number": number, "product_name": field(name), "supplier_sku": field(None),
        }) for number, name in enumerate(names, 1)]
        draft.subtotal = draft.tax = draft.total = None
        connection, cursor = MagicMock(), MagicMock()
        connection.cursor.return_value = cursor
        cursor.rowcount = 1
        def rows():
            query = cursor.execute.call_args.args[0]
            if "SELECT SupplierId, SupplierName" in query:
                return iter([(2, "Example Supplies")])
            if "SELECT InvoiceId" in query or "FROM dbo.SupplierProductCodes" in query:
                return iter([])
            if "SELECT ProductId, InternalSKU, Barcode" in query:
                return iter([(row[0], row[1], None) for row in catalog])
            return iter(catalog)
        cursor.__iter__.side_effect = rows
        cursor.fetchall.return_value = catalog
        def fetchone():
            query, *parameters = cursor.execute.call_args.args
            if "INSERT INTO dbo.Invoices" in query:
                return (10,)
            if "INSERT INTO dbo.Products" in query:
                return (12,)
            if "SELECT ProductId, Barcode" in query:
                return (parameters[0], None)
            raise AssertionError(f"Unexpected single-row query: {query}")
        cursor.fetchone.side_effect = fetchone
        with patch.object(posting, "connect", return_value=connection), \
                patch.object(posting, "validate_source_file", return_value=[]), \
                patch.object(posting, "lock_pending", return_value=SimpleNamespace(original_name="fake.pdf")), \
                patch.object(posting, "terminal_path", return_value="offline/fake.pdf"), \
                patch.object(posting, "finish_draft"), \
                patch.object(posting, "generate_internal_sku", return_value="NEW-000001"):
            result = posting.post_invoice(
                draft, original_file_name="fake.pdf", stored_file_path="offline/fake.pdf",
                approval=InvoiceApproval(approved=True, create_new_line_numbers=create),
                draft_id="offline-draft", draft_version=1,
            )
        return result, connection, [call.args[0] for call in cursor.execute.call_args_list]

    def test_posting_uses_one_locked_name_scan_but_keeps_per_line_active_checks(self):
        result, connection, queries = self.post_lines(
            ["Blue Pen", "Black Ink", "Red Pen"],
            [(5, "A", "BLUE-pen"), (6, "B", "Black Ink"), (7, "C", "Red Pen")],
        )
        scans = [q for q in queries if "SELECT ProductId, InternalSKU, ProductName" in q]
        self.assertEqual(len(scans), 1)
        self.assertIn("UPDLOCK, HOLDLOCK", scans[0])
        self.assertEqual(sum("SELECT ProductId, Barcode" in q for q in queries), 3)
        self.assertEqual(sum("SET QuantityOnHand" in q for q in queries), 3)
        self.assertEqual(result.line_count, 3)
        self.assertEqual(len(queries), 18)  # Includes four locked normalization-collision scans.
        connection.commit.assert_called_once()
        connection.rollback.assert_not_called()

    def test_new_product_is_seen_by_later_name_line_in_same_transaction(self):
        result, connection, queries = self.post_lines(["Blue Pen", "BLUE-pen"], [], create=(1,))
        self.assertEqual(result.created_internal_skus, ("NEW-000001",))
        self.assertEqual(sum("INSERT INTO dbo.Products" in q for q in queries), 1)
        self.assertEqual(sum("SELECT ProductId, InternalSKU, ProductName" in q for q in queries), 1)
        self.assertEqual(sum("SET QuantityOnHand" in q for q in queries), 2)
        connection.commit.assert_called_once()


class SourceReuseTests(OfflineTestCase):
    def fake_document(self):
        pages = [MagicMock() for _ in range(3)]
        for index, page in enumerate(pages, 1):
            page.number = index
            page.rect.width = page.rect.height = 100
            page.get_images.return_value = []
        document = MagicMock()
        document.__len__.return_value = 3
        document.__iter__.side_effect = lambda: iter(pages)
        return document

    def test_mixed_document_reuses_native_pages_and_keeps_two_independent_ocr_observations(self):
        document = self.fake_document()
        calls = []
        def read_page(page, number, dpi, psm, **kwargs):
            calls.append((number, dpi))
            return reader.PageReading(number, "Tesseract OCR" if number == 2 else "PDF text extraction", str(dpi))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.pdf"
            path.write_bytes(b"non-document fixture; opening is mocked")
            with patch.object(reader.pymupdf, "open", return_value=document) as opened, \
                    patch.object(reader, "_read_page", side_effect=read_page):
                primary = reader.read_invoice(path)
                reader.read_invoice(path, ocr_dpi=350)
                before = list(calls)
                calls.clear()
                primary = reader.read_invoice(path)
                corroboration = reader.read_invoice(path, ocr_dpi=350, _primary_reading=primary)
                self.assertEqual((len(before), len(calls)), (6, 4))
                self.assertEqual([dpi for number, dpi in calls if number == 2], [300, 350])
                self.assertIs(primary.pages[0], corroboration.pages[0])
                self.assertIsNot(primary.pages[1], corroboration.pages[1])
                self.assertEqual(opened.call_count, 4)  # Two opens for each strategy.

    def test_source_changes_or_changed_page_count_block(self):
        with patch.object(source, "source_file_hash", side_effect=["before", "after"]), \
                patch.object(source, "read_invoice", return_value=reading()):
            self.assertIn("source changed", source.validate_source_file(proposal(), "fake.pdf")[0])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fake.pdf"
            path.write_bytes(b"fake")
            with patch.object(reader.pymupdf, "open", return_value=self.fake_document()), \
                    patch.object(reader, "_read_page") as read_page:
                with self.assertRaisesRegex(reader.DocumentReadError, "pages changed"):
                    reader.read_invoice(path, _primary_reading=reading())
                read_page.assert_not_called()

    def test_deadline_and_existing_total_text_ceiling_block(self):
        for elapsed, text in ((601, "small"), (0, "x" * 30_000)):
            with self.subTest(elapsed=elapsed), TemporaryDirectory() as directory:
                path = Path(directory) / "fake.pdf"
                path.write_bytes(b"fake")
                document = self.fake_document()
                if elapsed == 0:
                    document.__len__.return_value = 4
                    page = list(document)[0]
                    document.__iter__.side_effect = lambda: iter([page] * 4)
                with patch.object(reader.pymupdf, "open", return_value=document), \
                        patch.object(reader.time, "monotonic", side_effect=[0] + [elapsed] * 8), \
                        patch.object(reader, "_read_page", side_effect=lambda p, n, *a, **k:
                                     reader.PageReading(n, "Tesseract OCR", text)):
                    with self.assertRaises(reader.DocumentReadError):
                        reader.read_invoice(path)

    def test_hash_is_bounded_and_matches_existing_digest(self):
        from hashlib import sha256
        with TemporaryDirectory() as directory:
            path = Path(directory) / "bytes.pdf"
            path.write_bytes(b"fictional bytes")
            self.assertEqual(reader.source_file_hash(path), sha256(path.read_bytes()).hexdigest())
            with patch.object(reader, "MAX_FILE_BYTES", 3):
                with self.assertRaises(reader.DocumentReadError):
                    reader.source_file_hash(path)


class RagContractTests(OfflineTestCase):
    def test_stub_contract_headers_timeout_request_shape_and_advisory_output(self):
        payload = {"answer": "Advisory context", "sources": [{"title": "Fictional catalog"}],
                   "evidence": ["example"], "search_mode": "hybrid"}
        for auth, header, value in (({"api_key": "fake-key"}, "X-api-key", "fake-key"),
                                    ({"bearer_token": "fake-token"}, "Authorization", "Bearer fake-token"),
                                    ({}, "Accept", "application/json")):
            with self.subTest(header=header), patch.object(rag, "urlopen") as opened:
                opened.return_value.__enter__.return_value = BytesIO(json.dumps(payload).encode())
                settings = rag.RagSettings(True, "https://offline.invalid", 3, **auth)
                result = rag.create_rag_context_tool(rag.RagClient(settings)).handler({"question": " Context? "})
                request = opened.call_args.args[0]
                self.assertEqual(request.full_url, "https://offline.invalid/api/ask")
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.get_header(header), value)
                self.assertEqual(json.loads(request.data), {"question": "Context?"})
                self.assertEqual(opened.call_args.kwargs, {"timeout": 3})
                self.assertEqual(result, payload)
                self.assertNotIn("fake-key", repr(settings))
                self.assertNotIn("fake-token", repr(settings))

    def test_disabled_default_and_invalid_configuration_never_open_http(self):
        with patch.object(rag, "load_dotenv"), patch.dict(os.environ, {}, clear=True), \
                patch.object(rag, "urlopen") as opened:
            self.assertFalse(rag.RagSettings.from_environment().enabled)
            with self.assertRaises(rag.RagClientError):
                rag.RagClient().ask("context?")
            for values in ({"RAG_ENABLED": "maybe"}, {"RAG_TIMEOUT_SECONDS": "31"},
                           {"RAG_BASE_URL": "file:///secrets"}, {"RAG_BASE_URL": "https://u:p@example.com"},
                           {"RAG_BASE_URL": "https://example.com?q=x"}, {"RAG_BASE_URL": "http://example.com"},
                           {"RAG_API_KEY": "x", "RAG_BEARER_TOKEN": "y"}):
                with self.subTest(values=values), patch.dict(os.environ, values, clear=True):
                    with self.assertRaises(rag.RagClientError):
                        rag.RagSettings.from_environment()
            opened.assert_not_called()

    def test_invalid_or_large_responses_fail_closed(self):
        client = rag.RagClient(rag.RagSettings(True, "https://offline.invalid", 1))
        for body in (b"[]", b"{}", b'{"answer":1}', b'{"answer":"ok","sources":null}',
                     b'{"answer":"ok","search_mode":3}', b'{"answer":"ok","sources":[1]}',
                     b'{"answer":"ok","evidence":[NaN]}', b"\xff", b"not json",
                     json.dumps({"answer": "ok", "sources": ["s"] * 21}).encode(),
                     json.dumps({"answer": "x" * 20_001}).encode(), b"x" * 128_001):
            with self.subTest(body_length=len(body)), patch.object(rag, "urlopen") as opened:
                opened.return_value.__enter__.return_value = BytesIO(body)
                with self.assertRaises(rag.RagClientError):
                    client.ask("context?")

    def test_http_timeout_and_redirect_do_not_retry_or_forward(self):
        client = rag.RagClient(rag.RagSettings(True, "https://offline.invalid", 1))
        for error in (TimeoutError(), URLError("offline"),
                      HTTPError("https://offline.invalid", 302, "redirect", {}, None)):
            with self.subTest(error=type(error)), patch.object(rag, "urlopen", side_effect=error) as opened:
                with self.assertRaises(rag.RagClientError):
                    client.ask("context?")
                opened.assert_called_once()
        self.assertIsNone(rag._NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.invalid"))


class SchemaCommandTests(OfflineTestCase):
    def connection(self):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        self.enterContext(patch.object(database, "connect", return_value=connection))
        return connection, connection.cursor.return_value

    def test_initialize_rejects_populated_database_before_ddl(self):
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (1,)
        with self.assertRaisesRegex(database.DatabaseConfigurationError, "not empty"):
            database.apply_schema(settings=MagicMock())
        self.assertFalse(any("CREATE TABLE" in c.args[0] for c in cursor.execute.call_args_list))
        connection.commit.assert_not_called()
        connection.close.assert_called_once()

    def test_initialize_runs_fresh_snapshot_once_with_version_and_guard(self):
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (0,)
        with patch.object(database, "_validate_schema") as validate:
            database.apply_schema(settings=MagicMock())
        queries = [c.args[0] for c in cursor.execute.call_args_list]
        self.assertIn("sp_getapplock", queries[0])
        self.assertIn("IF @@TRANCOUNT = 0 BEGIN TRANSACTION", queries[0])
        self.assertTrue(any("INSERT INTO dbo.SchemaVersion" in q and "(1, 4)" in q for q in queries))
        self.assertEqual(sum("CREATE TABLE dbo.ReviewDrafts" in q for q in queries), 1)
        validate.assert_called_once_with(cursor, 4)
        connection.commit.assert_called_once()
        connection.close.assert_called_once()

    def test_unversioned_database_requires_explicit_baseline_before_any_ddl(self):
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (None,)
        with self.assertRaisesRegex(database.DatabaseConfigurationError, "baseline"):
            database.migrate_schema()
        self.assertFalse(any("CREATE TABLE" in c.args[0] for c in cursor.execute.call_args_list))
        connection.commit.assert_not_called()

    def test_legacy_version_three_applies_only_four_and_records_version_in_transaction(self):
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (None,)
        with patch.object(database, "_validate_schema") as validate:
            self.assertEqual(database.migrate_schema(baseline_version=3), 4)
        queries = [c.args[0] for c in cursor.execute.call_args_list]
        self.assertEqual(sum("CREATE TABLE dbo.ReviewDrafts" in q for q in queries), 1)
        self.assertFalse(any("CREATE TABLE dbo.AgentRuns" in q for q in queries))
        self.assertEqual([c.args for c in validate.call_args_list], [(cursor, 3), (cursor, 4)])
        cursor.execute.assert_any_call("UPDATE dbo.SchemaVersion SET Version = ? WHERE Id = 1", 4)
        connection.commit.assert_called_once()
        connection.close.assert_called_once()

    def test_current_version_is_noop_and_future_version_is_rejected(self):
        for version in (4, 5):
            with self.subTest(version=version):
                connection, cursor = self.connection()
                cursor.fetchone.side_effect = [(123,), (version,)]
                with patch.object(database, "_validate_schema"):
                    if version == 4:
                        self.assertEqual(database.migrate_schema(), 4)
                        connection.commit.assert_called_once()
                    else:
                        with self.assertRaises(database.DatabaseConfigurationError):
                            database.migrate_schema()
                        connection.commit.assert_not_called()
                self.assertFalse(any("CREATE TABLE" in c.args[0] for c in cursor.execute.call_args_list))

    def test_migration_failure_never_commits_version_or_replaces_constraints(self):
        connection, cursor = self.connection()
        cursor.fetchone.return_value = (None,)
        def execute(sql, *args):
            if "CREATE TABLE dbo.ReviewDrafts" in sql:
                raise RuntimeError("simulated DDL failure")
        cursor.execute.side_effect = execute
        with patch.object(database, "_validate_schema"), self.assertRaisesRegex(RuntimeError, "DDL failure"):
            database.migrate_schema(baseline_version=3)
        connection.commit.assert_not_called()
        self.assertIs(connection.__exit__.call_args.args[0], RuntimeError)
        connection.close.assert_called_once()
        self.assertFalse(any("UPDATE dbo.SchemaVersion" in c.args[0] for c in cursor.execute.call_args_list))

    def test_schema_baseline_probe_blocks_missing_objects_or_inconsistent_versions(self):
        _, cursor = self.connection()
        cursor.fetchone.return_value = (None,)
        with self.assertRaisesRegex(database.DatabaseConfigurationError, "missing"):
            database._validate_schema(cursor, 3)
        # Seven base objects, then provenance/history/unique index, then absent draft.
        cursor.fetchone.side_effect = [(1,)] * 10 + [(0,)]
        database._validate_schema(cursor, 3)
        cursor.fetchone.side_effect = [(1,)] * 11
        with self.assertRaisesRegex(database.DatabaseConfigurationError, "migration 004"):
            database._validate_schema(cursor, 3)

