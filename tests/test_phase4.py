"""Controlled Phase 4 contracts. No database, OCR, network, or model work."""

from pydantic import StrictInt
from pydantic_ai import Tool
from pydantic_ai.messages import ModelMessagesTypeAdapter
from dataclasses import replace
from hashlib import sha256
import json
import os
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from invoice_app import access, database, document_reader, invoice_workflow, invoice_posting
from invoice_app import invoice_quarantine, review_drafts as drafts, rag_client
from invoice_app.invoice_agent import AgentRun, AgentSettings, InvoiceAgentError, OpenAIInvoiceAgent, ToolCallRecord
from invoice_app.invoice_models import InvoiceApproval
from invoice_app.resource_limits import MAX_INVOICE_TEXT, MAX_RAG_RESPONSE_BYTES, MAX_REQUEST_CHARS
from tests.helpers import OfflineTestCase, proposal, reading
from tests.test_agent import response, tool_call, fake_model, lookup_tool
from tests.test_extraction_flow import review_state
from invoice_app import invoice_review as review


DRAFT_ID = "00000000-0000-0000-0000-000000000004"


def saved_draft(**changes):
    run = AgentRun(proposal(), "fake-response", (), ())
    value = drafts.ReviewDraft(
        DRAFT_ID, "offline/inbox/fictional.pdf", "a" * 64, "fictional.pdf",
        json.loads(drafts.encode_snapshot(reading(), run, {1: 8})),
        "PendingReview", 3, None, None, False, None, "local:offline",
    )
    return replace(value, **changes)


class IdentityAndTransportTests(OfflineTestCase):
    def test_nicegui_upload_limit_rejects_declared_and_chunked_oversize(self):
        import asyncio
        import sys
        from unittest.mock import AsyncMock
        from starlette.formparsers import MultiPartException
        ui = MagicMock()
        ui.page.side_effect = lambda *args, **kwargs: lambda function: function
        framework = SimpleNamespace(app=SimpleNamespace(add_middleware=Mock()), ui=ui)
        with patch.dict(sys.modules, {"nicegui": framework,
                                      "invoice_app.ui.workbench": SimpleNamespace(Workbench=Mock())}):
            module = runpy.run_path(str(Path(__file__).resolve().parent.parent / "app.py"))
        limit = module["UploadLimit"]
        async def scenario():
            scope = {"type": "http", "path": "/_nicegui/client/fake/upload/1",
                     "headers": [(b"content-length", b"9")]}
            downstream, receive, send = AsyncMock(), AsyncMock(), AsyncMock()
            await limit(downstream)(scope, receive, send)
            downstream.assert_not_called()
            self.assertEqual(send.call_args_list[0].args[0]["status"], 413)
            scope["headers"] = []
            receive.return_value = {"type": "http.request", "body": b"123456789"}
            async def parser(scope, incoming, send):
                await incoming()
            with self.assertRaises(MultiPartException):
                await limit(parser)(scope, receive, send)
        with patch.dict(limit.__call__.__globals__, {"MAX_UPLOAD_BYTES": 8}):
            asyncio.run(scenario())

    def test_nicegui_permissions_check_the_effective_listener_and_reset_context(self):
        listener = SimpleNamespace(config=SimpleNamespace(host="127.0.0.1", uds=None, fd=None))
        fake_server = SimpleNamespace(Server=SimpleNamespace(instance=listener))
        import sys
        with patch.dict(sys.modules, {"nicegui.server": fake_server}), access.nicegui_access():
            self.assertTrue(access.require_permission("read").startswith("local:"))
            listener.config.host = "0.0.0.0"
            with self.assertRaises(access.AccessDenied):
                access.require_permission("post")
            listener.config.host, listener.config.fd = "127.0.0.1", 3
            with self.assertRaises(access.AccessDenied):
                access.require_permission("read")
        with patch("streamlit.get_option", return_value="0.0.0.0"), self.assertRaises(access.AccessDenied):
            access.require_permission("read")

    def test_shared_mode_and_nonloopback_override_fail_closed(self):
        for mode, address in (("shared", "127.0.0.1"), ("local", "0.0.0.0"), ("local", None)):
            with self.subTest(mode=mode, address=address), patch.dict(os.environ, {"APP_DEPLOYMENT": mode}), \
                    patch("streamlit.get_option", return_value=address), self.assertRaises(access.AccessDenied):
                access.require_permission("read")

    def test_read_review_and_post_are_independent_server_permissions(self):
        with patch.dict(os.environ, {"APP_LOCAL_PERMISSIONS": "read,review"}):
            self.assertTrue(access.require_permission("read").startswith("local:"))
            self.assertTrue(access.require_permission("review").startswith("local:"))
            with patch.object(invoice_posting, "connect") as sql, \
                    patch.object(invoice_posting, "validate_source_file") as source, \
                    self.assertRaises(access.AccessDenied):
                invoice_posting.post_invoice(proposal(), original_file_name="fictional.pdf",
                                             stored_file_path="fictional.pdf", approval=InvoiceApproval(approved=True))
            sql.assert_not_called()
            source.assert_not_called()
            with patch.object(invoice_workflow, "_prepare") as prepare, self.assertRaises(access.AccessDenied):
                invoice_workflow.process_extracted_invoice("fictional.pdf", original_file_name="fictional.pdf",
                    agent_run=AgentRun(proposal(), None, (), ()), approval=InvoiceApproval(approved=True))
            prepare.assert_not_called()
        with patch.dict(os.environ, {"APP_LOCAL_PERMISSIONS": "read"}), \
                patch.object(invoice_quarantine, "_safe_inbox_file") as source, self.assertRaises(access.AccessDenied):
            invoice_quarantine.quarantine_invoice("fictional.pdf", original_file_name="fictional.pdf", issues=("uncertain",))
        source.assert_not_called()
        with patch.dict(os.environ, {"APP_LOCAL_PERMISSIONS": "review,post"}), \
                patch("pyodbc.connect") as sql, self.assertRaises(access.AccessDenied):
            database.connect()
        sql.assert_not_called()

    def test_transport_settings_are_independent_and_production_checks_explicit_objects(self):
        for encrypted, trusted in ((True, False), (True, True), (False, False)):
            settings = database.DatabaseSettings("offline", "OfflineOnly", "driver", "sql", trusted,
                                                 user="least-privilege", password="fake;PWD=other}", encrypt=encrypted)
            text = settings.connection_string()
            self.assertIn(f"Encrypt={'yes' if encrypted else 'no'};", text)
            self.assertIn(f"TrustServerCertificate={'yes' if trusted else 'no'}", text)
            self.assertIn("PWD={fake;PWD=other}}}", text)
            self.assertNotIn("fake;PWD", repr(settings))
            with patch.dict(os.environ, {"APP_ENV": "production"}):
                if encrypted and not trusted:
                    self.assertIn("Encrypt=yes", settings.connection_string())
                else:
                    with self.assertRaises(database.DatabaseConfigurationError):
                        settings.connection_string()

    def test_environment_transport_defaults_verify_certificates(self):
        with patch("invoice_app.database.load_dotenv"), patch.dict(os.environ, {
            "SQL_SERVER": "offline", "SQL_DATABASE": "OfflineOnly", "SQL_AUTH": "windows",
            "SQL_ENCRYPT": "yes", "SQL_TRUST_SERVER_CERTIFICATE": "no", "APP_ENV": "production",
        }):
            settings = database.DatabaseSettings.from_environment()
            self.assertTrue(settings.encrypt)
            self.assertFalse(settings.trust_server_certificate)
            with patch.dict(os.environ, {"SQL_TRUST_SERVER_CERTIFICATE": "yes"}), self.assertRaises(database.DatabaseConfigurationError):
                database.DatabaseSettings.from_environment()


class DurableDraftTests(OfflineTestCase):
    def test_snapshot_roundtrip_preserves_proposals_decimal_strings_evidence_and_choices(self):
        call = ToolCallRecord("read_invoice_text", {"page_number": 1}, result={"text": "do not retain tool body"})
        run = AgentRun(proposal(), "fake-response", (call,), (), raw_proposal=proposal(), usage={"model_calls": 1})
        snapshot = json.loads(drafts.encode_snapshot(reading(), run, {1: 8}))
        restored_reading, restored, selected, new_lines = drafts.restore_snapshot(snapshot)
        self.assertEqual(restored_reading, reading())
        self.assertEqual(restored.proposal, run.proposal)
        self.assertEqual(restored.raw_proposal, run.raw_proposal)
        self.assertEqual(restored.proposal.items[0].unit_purchase_cost.value, "0.10")
        self.assertEqual((selected, new_lines), ({1: 8}, ()))
        self.assertNotIn("do not retain tool body", json.dumps(snapshot))
        self.assertEqual(snapshot["run"]["tools"][0]["name"], "read_invoice_text")

    def test_actual_ui_resume_restores_sql_proposal_without_reading_or_extracting(self):
        with patch.object(drafts, "load_draft", return_value=saved_draft()), \
                patch.object(review, "catalog_checks") as catalog, \
                patch.object(review, "read_invoice") as read, patch.object(review, "build_invoice_agent") as agent:
            resumed = review.resume_review(DRAFT_ID)
        self.assertEqual(resumed.agent_run.proposal, proposal())
        self.assertEqual(resumed.selected_products, {1: 8})
        self.assertEqual(resumed.draft_version, 3)
        catalog.assert_called_once()
        read.assert_not_called()
        agent.assert_not_called()
        self.assertIsNone(resumed.extraction_agent)

    def test_stale_terminal_changed_hash_and_unsaved_choices_are_rejected_under_lock(self):
        cases = [
            (saved_draft(), 2, "a" * 64, InvoiceApproval(approved=True, selected_products={1: 8})),
            (saved_draft(status="Processed"), 3, "a" * 64, InvoiceApproval(approved=True, selected_products={1: 8})),
            (saved_draft(), 3, "b" * 64, InvoiceApproval(approved=True, selected_products={1: 8})),
            (saved_draft(), 3, "a" * 64, InvoiceApproval(approved=True, selected_products={1: 9})),
        ]
        for draft, version, digest, approval in cases:
            with self.subTest(version=version, digest=digest, status=draft.status), \
                    patch.object(drafts, "_read", return_value=draft) as read, \
                    patch.object(drafts, "source_file", return_value=Path(draft.source_path)), \
                    patch.object(drafts, "file_hash", return_value=digest), self.assertRaises(drafts.DraftError):
                drafts.lock_pending(MagicMock(), DRAFT_ID, version, proposal=proposal(), approval=approval)
            self.assertTrue(read.call_args.kwargs["lock"])

    def test_terminal_draft_reload_returns_outcome_without_post_or_quarantine(self):
        terminal = saved_draft(status="Processed", invoice_id=10, target_path="offline/processed.pdf")
        with patch.object(invoice_workflow, "load_draft", return_value=terminal), \
                patch.object(drafts, "reconcile_draft", return_value=("file pending",)), \
                patch.object(invoice_posting, "post_invoice") as post, \
                patch.object(invoice_quarantine, "quarantine_invoice") as quarantine:
            result = invoice_workflow.process_extracted_invoice("missing-staged-file.pdf", original_file_name="fictional.pdf",
                agent_run=AgentRun(proposal(), None, (), ()), approval=InvoiceApproval(approved=True), draft_id=DRAFT_ID)
        self.assertEqual((result.status, result.invoice_id, result.reconciliation_warnings), ("Processed", 10, ("file pending",)))
        post.assert_not_called()
        quarantine.assert_not_called()

    def test_terminal_update_is_in_callers_transaction_and_keeps_recovery_pending(self):
        cursor = MagicMock()
        drafts.finish_draft(cursor, saved_draft(), 10, "Processed", "offline/processed.pdf", line_count=1)
        sql, *parameters = cursor.execute.call_args.args
        self.assertIn("UPDATE dbo.ReviewDrafts", sql)
        self.assertNotIn("FileReady = 1", sql)
        self.assertEqual(parameters[:2], ["Processed", 10])
        self.assertEqual(json.loads(parameters[3])["terminal_result"]["line_count"], 1)
        cursor.reset_mock()
        with self.assertRaises(drafts.DraftError):
            drafts.finish_draft(cursor, saved_draft(snapshot={"oversize": "x" * 1_000_000}),
                                10, "Processed", "offline/processed.pdf")
        cursor.execute.assert_not_called()

    def test_save_uses_versioned_sql_row_and_preserves_consumed_ocr_budget(self):
        snapshot = dict(saved_draft().snapshot, ocr_attempted_pages=[1])
        saved = saved_draft(snapshot=snapshot)
        connection = MagicMock()
        with patch.object(drafts, "connect", return_value=connection), \
                patch.object(drafts, "lock_pending", return_value=saved) as lock, \
                patch.object(drafts, "load_draft", return_value=replace(saved, version=4)):
            result = drafts.save_draft(DRAFT_ID, 3, reading=reading(), agent_run=AgentRun(proposal(), None, (), ()),
                                      selected_products={1: 9})
        self.assertEqual(result.version, 4)
        lock.assert_called_once_with(connection.cursor.return_value, DRAFT_ID, 3, settings=None)
        sql, snapshot_json, actor, status, draft_id = connection.cursor.return_value.execute.call_args.args
        self.assertIn("Version = Version + 1", sql)
        self.assertEqual(json.loads(snapshot_json)["selected_products"], {"1": 9})
        self.assertEqual(json.loads(snapshot_json)["ocr_attempted_pages"], [1])
        self.assertEqual((status, draft_id), ("PendingReview", DRAFT_ID))
        connection.commit.assert_called_once()

    def test_ocr_page_reservation_survives_restart_and_rejects_another_attempt(self):
        connection = MagicMock()
        with patch.object(drafts, "connect", return_value=connection), \
                patch.object(drafts, "lock_pending", return_value=saved_draft()):
            self.assertEqual(drafts.reserve_ocr_retry(DRAFT_ID, 3, 1), 4)
        snapshot = json.loads(connection.cursor.return_value.execute.call_args.args[1])
        self.assertEqual(snapshot["ocr_attempted_pages"], [1])
        connection.commit.assert_called_once()
        after_restart = saved_draft(version=4, snapshot=snapshot)
        with patch.object(drafts, "connect", return_value=MagicMock()), \
                patch.object(drafts, "lock_pending", return_value=after_restart), self.assertRaises(drafts.DraftError):
            drafts.reserve_ocr_retry(DRAFT_ID, 4, 1)

    def test_actual_extraction_handler_reserves_before_ocr_and_updates_ui_version(self):
        events = Mock()
        reserve = Mock(return_value=4)
        handler = Mock(return_value="alternate fictional evidence")
        events.attach_mock(reserve, "reserve")
        events.attach_mock(handler, "ocr")
        def read_page(page_number: StrictInt):
            return handler({"page_number": page_number})
        tool = Tool(read_page, name="read_invoice_text", takes_ctx=False, strict=True, sequential=True)
        client = fake_model()
        client.reply.side_effect = [response(calls=[tool_call("read_invoice_text", '{"page_number":1}')]), response(draft=proposal())]
        agent = OpenAIInvoiceAgent(model=client, settings=AgentSettings(model="offline-fake"), tools=(tool,))
        draft = review_state(reading=reading(), draft_id=DRAFT_ID, draft_version=3)
        with patch.object(review, "build_invoice_agent", return_value=agent), \
                patch.object(drafts, "load_draft", return_value=saved_draft()), \
                patch.object(review, "reserve_ocr_retry", reserve):
            review.extract_draft(draft)
        self.assertEqual(draft.draft_version, 4)
        self.assertEqual([call[0] for call in events.mock_calls], ["reserve", "ocr"])
        reserve.assert_called_once_with(DRAFT_ID, 3, 1, settings=draft.source)

    def test_missing_draft_cannot_bypass_the_posting_boundary(self):
        with patch.object(invoice_posting, "connect") as sql, self.assertRaisesRegex(invoice_posting.InvoicePostingError, "durable review"):
            invoice_posting.post_invoice(proposal(), original_file_name="fictional.pdf", stored_file_path="fictional.pdf",
                                         approval=InvoiceApproval(approved=True))
        sql.assert_not_called()

    def test_fresh_schema_and_additive_migration_have_the_same_contract(self):
        schema = Path("sql/schema.sql").read_text(encoding="utf-8")
        migration = Path("sql/migrations/004_review_drafts.sql").read_text(encoding="utf-8")
        start = "CREATE TABLE dbo.ReviewDrafts"
        # Compare the durable-review contract only; the fresh snapshot also has
        # the Phase 6 installation-version marker after this section.
        review_schema = schema.split("/* Fresh snapshot includes migrations", 1)[0]
        self.assertEqual(review_schema[review_schema.index(start):].strip(), migration[migration.index(start):].strip())


class StagedRecoveryTests(OfflineTestCase):
    def test_crash_after_rename_before_sql_flag_is_recoverable_for_every_terminal_status(self):
        for status in ("Processed", "Duplicate", "Quarantined"):
            with self.subTest(status=status), TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "inbox").mkdir()
                source = root / "inbox" / "fictional.pdf"
                source.write_bytes(b"disposable fictional bytes; no document parsing")
                draft = saved_draft(source_path=str(source), source_hash=sha256(source.read_bytes()).hexdigest(), status=status, invoice_id=10)
                with patch.object(drafts, "DATA_DIR", root):
                    draft = replace(draft, target_path=drafts.terminal_path(draft, status))
                    drafts.reconcile_file(draft)
                    self.assertFalse(source.exists())
                    self.assertTrue(Path(draft.target_path).is_file())
                    # Same SQL row still has FileReady=False after a crash; this is safe.
                    drafts.reconcile_file(draft)
                    self.assertEqual(sha256(Path(draft.target_path).read_bytes()).hexdigest(), draft.source_hash)

    def test_missing_changed_or_conflicting_files_are_preserved(self):
        with TemporaryDirectory() as folder, patch.object(drafts, "DATA_DIR", Path(folder)):
            root = Path(folder)
            (root / "inbox").mkdir()
            source = root / "inbox" / "fictional.pdf"
            draft = saved_draft(source_path=str(source), status="Processed", invoice_id=10)
            draft = replace(draft, target_path=drafts.terminal_path(draft, draft.status))
            with self.assertRaises(drafts.DraftError):
                drafts.reconcile_file(draft)
            source.write_bytes(b"changed fictional content")
            with self.assertRaises(drafts.DraftError):
                drafts.reconcile_file(draft)
            target = Path(draft.target_path)
            target.parent.mkdir()
            target.write_bytes(b"preserve existing destination")
            with self.assertRaises(drafts.DraftError):
                drafts.reconcile_file(draft)
            self.assertEqual(source.read_bytes(), b"changed fictional content")
            self.assertEqual(target.read_bytes(), b"preserve existing destination")

    def test_file_failure_does_not_prevent_atomic_history_marker_and_repeat_skips_insert(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.fetchone.return_value = (41,)
        draft = saved_draft(status="Processed", invoice_id=10, target_path="offline/processed.pdf")
        with patch.object(drafts, "connect", return_value=connection), \
                patch.object(drafts, "_read", return_value=draft), \
                patch.object(drafts, "reconcile_file", side_effect=OSError("forced rename failure")):
            warnings = drafts.reconcile_draft(DRAFT_ID)
        self.assertEqual(len(warnings), 1)
        statements = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(any("INSERT INTO dbo.AgentRuns" in sql for sql in statements))
        self.assertIn("AgentRunId = ?", statements[-1])
        self.assertEqual(cursor.execute.call_args.args[1:], (41, DRAFT_ID))
        connection.commit.assert_called_once()
        with patch.object(drafts, "connect", return_value=MagicMock()), \
                patch.object(drafts, "_read", return_value=replace(draft, agent_run_id=41)), \
                patch.object(drafts, "reconcile_file"), patch.object(drafts, "record_agent_run") as record:
            self.assertEqual(drafts.reconcile_draft(DRAFT_ID), ())
        record.assert_not_called()

    def test_history_failure_leaves_file_recovery_successful_and_history_retryable(self):
        connection = MagicMock()
        draft = saved_draft(status="Quarantined", invoice_id=10, target_path="offline/quarantine.pdf")
        with patch.object(drafts, "connect", return_value=connection), \
                patch.object(drafts, "_read", return_value=draft), patch.object(drafts, "reconcile_file"), \
                patch.object(drafts, "record_agent_run", side_effect=RuntimeError("forced SQL history failure")):
            warnings = drafts.reconcile_draft(DRAFT_ID)
        self.assertEqual(len(warnings), 1)
        self.assertIn("history reconciliation", warnings[0])
        self.assertFalse(any("AgentRunId = ?" in call.args[0] for call in connection.cursor.return_value.execute.call_args_list))
        connection.commit.assert_called_once()
        connection.rollback.assert_called_once()


class ResourceLimitTests(OfflineTestCase):
    def test_model_rejects_oversized_invoice_before_any_request(self):
        client = fake_model()
        agent = OpenAIInvoiceAgent(model=client, settings=AgentSettings(model="offline-fake"))
        with self.assertRaisesRegex(InvoiceAgentError, "request limit"):
            agent.extract("x" * (MAX_INVOICE_TEXT + 1))
        client.reply.assert_not_called()
        with self.assertRaises(InvoiceAgentError):
            AgentSettings(model="offline-fake", max_model_calls=11)

    def test_tool_output_and_arguments_are_bounded_before_followup(self):
        client = fake_model()
        client.reply.side_effect = [response(calls=[tool_call()]), response(draft=proposal())]
        tool = lookup_tool(lambda arguments: "x" * 20_001)
        agent = OpenAIInvoiceAgent(model=client, settings=AgentSettings(model="offline-fake"), tools=(tool,))
        run = agent.extract("fictional text")
        self.assertIsNone(run.tool_calls[0].result)
        self.assertEqual(run.tool_calls[0].error, "Approved tool failed.")
        self.assertLess(len(ModelMessagesTypeAdapter.dump_json(client.reply.call_args.kwargs["messages"])), MAX_REQUEST_CHARS)
        client.reply.reset_mock()
        client.reply.side_effect = [response(calls=[tool_call(arguments='{"x":"' + "x" * 4001 + '"}')])]
        with self.assertRaisesRegex(InvoiceAgentError, "arguments exceed"):
            agent.extract("different fictional text")

    def test_document_pages_pixels_and_text_block_without_rendering_or_ocr(self):
        page = MagicMock()
        page.rect.width, page.rect.height = 100_000, 100_000
        with self.assertRaises(document_reader.DocumentReadError):
            document_reader._check_document([page], 300)
        with self.assertRaises(document_reader.DocumentReadError):
            document_reader._check_document([page] * 21, 300)
        page.get_pixmap.assert_not_called()
        with self.assertRaises(document_reader.DocumentReadError):
            document_reader._check_text("x" * 30_001)
        page.rect.width, page.rect.height = 100, 100
        page.get_images.return_value = [(1, 0, 100_000, 100_000)]
        with self.assertRaisesRegex(document_reader.DocumentReadError, "Embedded"):
            document_reader._check_document([page], 300)

    def test_rag_request_disabled_and_oversized_response_are_bounded(self):
        off = rag_client.RagClient(rag_client.RagSettings(False, "https://offline.invalid", 1))
        on = rag_client.RagClient(rag_client.RagSettings(True, "https://offline.invalid", 1))
        with patch.object(rag_client, "urlopen") as open_url:
            with self.assertRaises(rag_client.RagClientError):
                off.ask("fictional question")
            with self.assertRaises(rag_client.RagClientError):
                on.ask("x" * 2001)
            open_url.assert_not_called()
            fake_response = open_url.return_value.__enter__.return_value
            fake_response.read.return_value = b"x" * (MAX_RAG_RESPONSE_BYTES + 1)
            with self.assertRaisesRegex(rag_client.RagClientError, "byte limit"):
                on.ask("fictional question")
            fake_response.read.assert_called_once_with(MAX_RAG_RESPONSE_BYTES + 1)

    def test_ocr_output_is_file_backed_bounded_and_retains_existing_timeout(self):
        page = MagicMock()
        page.get_text.return_value = ""
        page.get_pixmap.return_value.tobytes.return_value = b"fictional image bytes"
        def fake_ocr(*args, **kwargs):
            self.assertEqual(kwargs["timeout"], 30)
            self.assertEqual(kwargs["stderr"], document_reader.subprocess.DEVNULL)
            kwargs["stdout"].write(b"x" * 120_001)
        with patch.object(document_reader.subprocess, "run", side_effect=fake_ocr), \
                self.assertRaisesRegex(document_reader.DocumentReadError, "OCR text exceeds"):
            document_reader._read_page(page, 1, 300, 4)
