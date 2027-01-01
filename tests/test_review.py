"""Review behavior with fake readers, SQL, agents and UI; no external work."""

from dataclasses import replace
from pathlib import Path
import asyncio
from contextlib import contextmanager
import runpy
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from invoice_app import invoice_review as review, inventory_views
from invoice_app.inventory_lookup import apply_product_choice, match_products
from invoice_app.invoice_agent import AgentRun, InvoiceAgentError
from invoice_app.invoice_models import CatalogProduct
from tests.helpers import OfflineTestCase, proposal, reading
from tests.test_extraction_flow import review_state
from invoice_app.storage.base import get_store, using_store, StorageSettings, StorageError


PEN = CatalogProduct(5, "EXISTING-5", "Blue Pen")
INK = CatalogProduct(6, "EXISTING-6", "Black Ink")


class ReviewTests(OfflineTestCase):
    def run_result(self):
        return AgentRun(proposal(), "fake-response", (), ())

    def test_identifier_precedence_ambiguity_and_explicit_choices(self):
        # Cases model reviewer intent and observed catalog changes, including
        # identifiers that disagree and a deliberate override of a name match.
        cases = [
            ((PEN,), (), (INK,), None, False, "matched", 5),
            ((), (PEN,), (INK,), None, False, "matched", 5),
            ((PEN,), (PEN,), (), None, False, "matched", 5),
            ((PEN,), (INK,), (), 5, False, "conflict", None),
            ((PEN,), (), (), 6, False, "conflict", None),
            ((), (), (PEN, INK), None, False, "ambiguous", None),
            ((), (), (PEN, INK), 6, False, "matched", 6),
            ((), (), (PEN,), 6, False, "matched", 6),
            ((), (), (PEN,), None, True, "conflict", None),
            ((), (), (), None, False, "unmatched", None),
            ((), (), (), None, True, "new", None),
            ((), (), (), None, 1, "unmatched", None),
            ((), (), (), 5, True, "conflict", None),
        ]
        for supplier, barcode, names, selected, create, status, product_id in cases:
            with self.subTest(supplier=supplier, barcode=barcode, names=names, selected=selected, create=create):
                result = apply_product_choice(match_products(supplier, barcode, names), selected, create)
                self.assertEqual(result.status, status)
                if product_id is not None:
                    self.assertEqual(result.product.product_id, product_id)
        failed = match_products((PEN,), (), lookup_errors=("SQL unavailable",))
        self.assertEqual(apply_product_choice(failed, 5).status, "lookup_error")

    def test_readiness_uses_the_same_policy_and_never_treats_unsaved_choices_as_ready(self):
        run = self.run_result()
        draft = review_state(agent_run=run, match_results={1: match_products((PEN,), ())})
        with patch.object(Path, "is_file", return_value=True):
            self.assertTrue(review.draft_posting_ready(draft, run))
            draft.selected_products = {1: 6}
            self.assertFalse(review.draft_posting_ready(draft, run))
            draft.selected_products = {1: 5}
            draft.persistence_error = "save failed"
            self.assertFalse(review.draft_posting_ready(draft, run))
            draft.persistence_error = None
            draft.match_results = {1: match_products((PEN,), (INK,))}
            self.assertFalse(review.draft_posting_ready(draft, run))

    def test_initial_and_failed_upload_retry_save_reading_before_paid_extraction(self):
        for retry in (False, True):
            with self.subTest(retry=retry):
                draft = review_state()
                calls = Mock()
                with patch.object(review, "read_invoice", return_value=reading()) as read, \
                        patch.object(review, "save_review", return_value=True) as save, \
                        patch.object(review, "extract_draft", return_value=self.run_result()) as extract, \
                        patch.object(review, "catalog_checks") as catalog:
                    for name, action in (("read", read), ("save", save), ("extract", extract), ("catalog", catalog)):
                        calls.attach_mock(action, name)
                    review.read_and_extract(draft, retry=retry)
                self.assertEqual([call[0] for call in calls.mock_calls], ["read", "save", "extract", "save", "catalog"])
                self.assertIsNotNone(draft.agent_run)
                self.assertEqual([event["status"] for event in draft.events], ["Completed", "Completed"])

    def test_failed_reading_save_stops_before_a_paid_request(self):
        draft = review_state()
        with patch.object(review, "read_invoice", return_value=reading()), \
                patch.object(review, "save_review", return_value=False), \
                patch.object(review, "extract_draft") as extract:
            review.read_and_extract(draft)
        extract.assert_not_called()

    def test_saved_proposal_or_changed_version_retry_restores_without_extracting(self):
        for saved_status, saved_version, run in (("PendingReview", 1, self.run_result()),
                                                ("Processed", 1, None), ("PendingReview", 2, None)):
            with self.subTest(status=saved_status, version=saved_version, has_run=run is not None):
                draft = review_state(agent_run=run)
                with patch("invoice_app.review_drafts.load_draft", return_value=SimpleNamespace(status=saved_status, version=saved_version)), \
                        patch.object(review, "resume_review", return_value=draft) as resume, \
                        patch.object(review, "read_and_extract") as extract:
                    self.assertIs(review.retry_failed_upload(draft), draft)
                resume.assert_called_once_with(draft.draft_id)
                extract.assert_not_called()

    def test_extraction_retry_replaces_choices_only_after_a_successful_proposal(self):
        for failure in (False, True):
            with self.subTest(failure=failure):
                draft = review_state(reading=reading(), agent_run=self.run_result(), selected_products={1: 5})
                with patch.object(Path, "is_file", return_value=True), \
                        patch.object(review, "extract_draft", return_value=self.run_result(),
                                     side_effect=InvoiceAgentError("fake extraction failure") if failure else None), \
                        patch.object(review, "save_review", return_value=True), \
                        patch.object(review, "catalog_checks"), patch.object(review, "quarantine_failed_draft") as quarantine:
                    review.retry_extraction(draft)
                self.assertEqual(draft.selected_products, {1: 5} if failure else {})
                quarantine.assert_not_called()

    def test_initial_extraction_failure_retains_automatic_whole_invoice_quarantine(self):
        draft = review_state()
        with patch.object(review, "read_invoice", return_value=reading()), \
                patch.object(review, "save_review", return_value=True), \
                patch.object(review, "extract_draft", side_effect=InvoiceAgentError("fake failure")), \
                patch.object(review, "quarantine_failed_draft") as quarantine:
            review.read_and_extract(draft)
        quarantine.assert_called_once_with(draft, "AI extraction failed: fake failure")

    def test_typed_search_retains_display_events_and_barcode_compatibility(self):
        draft = review_state()
        coded = replace(INK, barcode="other-code")
        with patch("invoice_app.inventory_views.search_catalog_products", return_value=[PEN, coded]):
            review.search_line_catalog(draft, 1, "Pen")
        self.assertEqual(review.compatible_products(draft.catalog_search_results[1], "invoice-code"), [PEN])
        self.assertEqual(draft.events[0]["details"]["results"][0]["Product ID"], 5)
        self.assertEqual(draft.events[0]["details"]["results"][0]["Product"], "Blue Pen")

    def test_catalog_search_keeps_bounded_results_literal_text_and_typed_values(self):
        connection = MagicMock()
        cursor = connection.__enter__.return_value.cursor.return_value
        cursor.__iter__.side_effect = lambda: iter([(5, "EXISTING-5", "Blue %_! Pen", None, "3.0000", "0.1000"),
                                                  (6, "EXISTING-6", "Another %_! Pen", None, "1", "1")])
        with patch.object(inventory_views, "connect", return_value=connection) as sql, \
                patch.object(inventory_views, "validate_identifier_collisions"):
            self.assertEqual(inventory_views.search_catalog_products("x"), [])
            sql.assert_not_called()
            products = inventory_views.search_catalog_products("%_!", limit=1)
        query, *parameters = cursor.execute.call_args.args
        self.assertIn("WHERE IsActive = 1", query)
        self.assertEqual(parameters, [])
        self.assertNotIn("%_!", query)
        self.assertEqual(products, [replace(PEN, product_name="Blue %_! Pen", quantity_on_hand="3.0000", purchase_cost="0.1000")])

    def test_upload_stages_safe_unique_names_and_preserves_unregistered_bytes(self):
        # Disposable non-invoice bytes only; the real SQL registrar is replaced.
        with TemporaryDirectory() as folder, patch.object(review, "INBOX_DIR", Path(folder)), \
                patch.object(review, "create_draft", side_effect=review.DraftError("SQL unavailable")):
            for _ in range(2):
                with self.assertRaisesRegex(review.DraftError, "preserved in the inbox"):
                    review.start_invoice_review("../../fictional.pdf", b"fictional bytes", "hash")
            paths = list(Path(folder).iterdir())
            self.assertEqual(len(paths), 2)
            self.assertTrue(all(path.parent == Path(folder) and path.read_bytes() == b"fictional bytes" for path in paths))

    def test_approval_is_not_resumed_or_repeated_after_an_unknown_outcome(self):
        draft = review_state(agent_run=self.run_result())
        with patch.object(review, "draft_posting_ready", return_value=True), \
                patch.object(review, "process_extracted_invoice", side_effect=review.InvoiceWorkflowError("reload SQL")) as post, \
                patch.object(review, "quarantine_extracted_invoice") as quarantine:
            review.approve_invoice(draft)
        post.assert_called_once()
        quarantine.assert_not_called()
        self.assertIsNone(draft.workflow_result)
        self.assertEqual(draft.workflow_error, "reload SQL")
        self.assertFalse(draft.posting_in_progress)

    def test_source_binding_is_nested_and_does_not_change_other_contexts(self):
        from contextvars import Context
        original = get_store()
        first = get_store(StorageSettings("sqlite", Path("offline/first.sqlite3")))
        second = get_store(StorageSettings("json", Path("offline/second.json")))
        with using_store(first):
            self.assertIs(get_store(), first)
            self.assertEqual(Context().run(get_store).identity, original.identity)
            with using_store(second):
                self.assertIs(get_store(), second)
                self.assertIs(get_store(first), first)
            self.assertIs(get_store(), first)
        self.assertEqual(get_store().identity, original.identity)
        for kind, path in (("json", "wrong.xlsx"), ("excel", "wrong.json"),
                           ("sqlite", r"\\server\share\inventory.sqlite3")):
            with self.subTest(kind=kind), self.assertRaises(StorageError):
                StorageSettings(kind, Path(path))

    def test_corrections_preserve_evidence_and_raw_values_and_clear_old_choices(self):
        draft = review_state(agent_run=self.run_result(), reading=reading(),
                             selected_products={1: 5}, new_product_lines=[1])
        raw = draft.agent_run.proposal.model_copy(deep=True)
        saved = SimpleNamespace(status="PendingReview", version=draft.draft_version)
        with patch.object(review, "review_source", return_value=SimpleNamespace(load_draft=Mock(return_value=saved))), \
                patch.object(review, "save_review", return_value=True), patch.object(review, "catalog_checks") as catalog:
            review.correct_review(draft, {"invoice_number": "00042", "1.unit_purchase_cost": "NaN"})
        self.assertEqual(draft.agent_run.proposal.invoice_number.value, "00042")
        self.assertEqual(draft.agent_run.proposal.invoice_number.evidence, raw.invoice_number.evidence)
        self.assertEqual(draft.agent_run.raw_proposal, raw)
        self.assertEqual(draft.selected_products, {})
        self.assertEqual(draft.new_product_lines, [])
        self.assertTrue(draft.agent_run.validation_issues)
        self.assertFalse(review.draft_posting_ready(draft, draft.agent_run))
        catalog.assert_called_once()

    def test_stale_correction_never_mutates_or_saves_the_proposal(self):
        draft = review_state(agent_run=self.run_result(), reading=reading())
        original = draft.agent_run
        saved = SimpleNamespace(status="PendingReview", version=draft.draft_version + 1)
        with patch.object(review, "review_source", return_value=SimpleNamespace(load_draft=Mock(return_value=saved))), \
                patch.object(review, "save_review") as save, self.assertRaises(review.DraftError):
            review.correct_review(draft, {"1.quantity": "10"})
        self.assertIs(draft.agent_run, original)
        save.assert_not_called()

    def test_unknown_posting_outcome_requires_reload_before_another_post(self):
        draft = review_state(agent_run=self.run_result(), workflow_error="Unknown commit outcome")
        with patch.object(review, "process_extracted_invoice") as post:
            review.approve_invoice(draft, record_duplicate=True)
        post.assert_not_called()
        self.assertFalse(review.draft_posting_ready(draft, draft.agent_run))

    def test_nicegui_controller_ignores_repeated_clicks_and_keeps_clients_separate(self):
        # Import presentation against minimal UI doubles, not a running web server.
        ui = MagicMock()
        ui.refreshable.side_effect = lambda function: function
        fake_pages = SimpleNamespace(render_history=Mock(), render_inventory=Mock(),
                                     render_settings=Mock(), table=Mock())
        async def scenario():
            released = asyncio.Event()
            async def io_bound(callback, *args, **kwargs):
                await released.wait()
                return callback(*args, **kwargs)
            framework = SimpleNamespace(ui=ui, run=SimpleNamespace(io_bound=io_bound),
                                        events=SimpleNamespace(UploadEventArguments=object))
            with patch.dict(sys.modules, {"nicegui": framework, "invoice_app.ui.pages": fake_pages}):
                module = runpy.run_path(str(Path(__file__).resolve().parent.parent / "invoice_app/ui/workbench.py"))
            first, second = module["Workbench"](), module["Workbench"]()
            first.draw = SimpleNamespace(refresh=Mock())
            first.call = Mock(return_value="completed")
            first.source = SimpleNamespace(inventory=Mock())
            first.load_rows = AsyncMock()
            active_client = []
            @contextmanager
            def live_client():
                active_client.append(True)
                try:
                    yield
                finally:
                    active_client.pop()
            # NiceGUI Client contexts are reusable; recreate the test context.
            class ClientContext:
                def __enter__(self):
                    self.context = live_client()
                    return self.context.__enter__()
                def __exit__(self, *args):
                    return self.context.__exit__(*args)
            first.client = ClientContext()
            def accepted(value):
                self.assertTrue(active_client, "Completion feedback needs a live page context")
            accept = Mock(side_effect=accepted)
            action = asyncio.create_task(first.perform("Posting approved invoice", Mock(), accept=accept))
            await asyncio.sleep(0)
            await first.perform("Repeated click", Mock())
            navigation = asyncio.create_task(first.change_view(SimpleNamespace(value="Inventory")))
            await asyncio.sleep(0)
            self.assertTrue(first.pending_records)
            first.load_rows.assert_not_called()
            self.assertTrue(first.lock.locked())
            self.assertFalse(second.lock.locked())
            first.edits["1.quantity"] = "3"
            self.assertEqual(second.edits, {})
            released.set()
            await action
            await navigation
            first.call.assert_called_once()
            accept.assert_called_once_with("completed")
            self.assertFalse(first.lock.locked())
            first.load_rows.assert_awaited_once()
            self.assertFalse(first.pending_records)
        asyncio.run(scenario())

    def test_ui_composes_the_service_and_renders_typed_catalog_rows(self):
        st = MagicMock()
        st.get_option.return_value = "127.0.0.1"
        st.tabs.return_value = [MagicMock() for _ in range(3)]
        st.columns.side_effect = lambda widths: [MagicMock() for _ in range(widths if isinstance(widths, int) else len(widths))]
        st.session_state = {}
        st.file_uploader.return_value = None
        st.selectbox.return_value = None
        st.button.return_value = False
        with patch.dict(sys.modules, {"streamlit": st}):
            ui = runpy.run_path(str(Path(__file__).resolve().parent.parent / "invoice_app/ui/streamlit_fallback.py"))
            draft = review_state(agent_run=self.run_result(), match_results={1: match_products((PEN,), ())})
            ui["_render_line_review"](draft, draft.agent_run)
        rows = st.dataframe.call_args_list[0].args[0]
        self.assertEqual(rows[0]["Suggested catalog match"], "Blue Pen · EXISTING-5")
        self.assertEqual(rows[0]["Match status"], "Matched by supplier SKU")
        self.assertIs(ui["approve_invoice"], review.approve_invoice)
