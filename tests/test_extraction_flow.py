"""Focused fake-client checks for shared composition and deterministic review."""

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from invoice_app.agent_tools import build_invoice_agent, check_invoice_catalog
from invoice_app.document_reader import DocumentReadError, InvoiceReading, PageReading
from invoice_app.document_tools import create_ocr_retry_tool
from invoice_app.invoice_agent import AgentRun, AgentSettings, InvoiceAgentError
from invoice_app.invoice_models import InvoiceProposal
from invoice_app.rag_client import RagAnswer, RagClientError, RagSettings, create_rag_context_tool
from tests.helpers import OfflineTestCase, field, proposal, reading
from tests.test_agent import response, tool_call


SETTINGS = AgentSettings(model="offline-fake")
RAG_OFF = RagSettings(enabled=False, base_url="http://offline.invalid", timeout_seconds=1)
RAG_ON = RagSettings(enabled=True, base_url="http://offline.invalid", timeout_seconds=1)
PRODUCT = {"product_id": 5, "product_name": "Blue Pen", "internal_sku": "EXISTING-5", "barcode": None}


def workbench_functions(**overrides):
    """Run actual workbench handlers with fakes, without launching Streamlit UI."""
    path = Path(__file__).resolve().parent.parent / "app.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {"_utc_now", "_add_event", "_record_agent_tool_events", "_extract_draft", "_catalog_checks"}
    functions = ast.Module(body=[node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names], type_ignores=[])
    from datetime import datetime, timezone
    namespace = dict(
        datetime=datetime, timezone=timezone, AgentRun=AgentRun, InvoiceAgentError=InvoiceAgentError,
        InvoiceProposal=InvoiceProposal, build_invoice_agent=build_invoice_agent,
        check_invoice_catalog=check_invoice_catalog, st=SimpleNamespace(session_state={}),
        require_permission=Mock(),
    )
    namespace.update(overrides)
    exec(compile(functions, str(path), "exec"), namespace)
    return namespace


class CompositionTests(OfflineTestCase):
    def make_agent(self, client, *, scanned=False, advisory=RAG_OFF):
        return build_invoice_agent("fictional.pdf", reading(scanned=scanned), client=client,
                                   settings=SETTINGS, rag_settings=advisory)

    def test_digital_extraction_needs_one_call_and_exposes_no_sql_tools(self):
        client = Mock()
        client.responses.parse.return_value = response(draft=proposal())
        with patch("invoice_app.agent_tools.create_rag_context_tool") as rag:
            agent = self.make_agent(client)
        self.assertEqual(agent.tools, {})
        rag.assert_not_called()
        run = agent.extract("Fictional evidence")
        self.assertEqual(run.usage["model_calls"], 1)
        self.assertEqual(client.responses.parse.call_args.kwargs["tools"], [])

    def test_scanned_retry_is_the_only_default_capability(self):
        client = Mock()
        client.responses.parse.side_effect = [
            response(calls=[tool_call("read_invoice_text", '{"page_number":1}')]),
            response(draft=proposal()),
        ]
        with patch("invoice_app.document_tools.read_invoice_page", return_value=PageReading(1, "Tesseract OCR", "alternate text")) as retry:
            agent = self.make_agent(client, scanned=True)
            run = agent.extract("Fictional evidence")
        self.assertEqual(list(agent.tools), ["read_invoice_text"])
        retry.assert_called_once_with(Path("fictional.pdf"), 1, ocr_dpi=450, ocr_psm=6)
        self.assertEqual(run.tool_calls[0].result["text"], "alternate text")

    def test_deliberately_enabled_advisory_returns_genuine_outcome(self):
        client = Mock()
        client.responses.parse.side_effect = [
            response(calls=[tool_call("retrieve_supplier_context", '{"question":"Supplier layout?"}')]),
            response(draft=proposal()),
        ]
        answer = RagAnswer("advisory only", ["saved source"], ["saved evidence"], "fake")
        with patch("invoice_app.rag_client.RagClient.ask", return_value=answer) as ask:
            agent = self.make_agent(client, advisory=RAG_ON)
            run = agent.extract("Fictional evidence")
        ask.assert_called_once_with("Supplier layout?")
        self.assertEqual(list(agent.tools), ["retrieve_supplier_context"])
        self.assertEqual(run.tool_calls[0].result, answer.as_tool_result())
        self.assertIsNotNone(run.tool_calls[0].completed_at)
        self.assertEqual(run.validation_issues, ())

    def test_advisory_failure_does_not_invent_context_or_block_valid_extraction(self):
        client = Mock()
        client.responses.parse.side_effect = [
            response(calls=[tool_call("retrieve_supplier_context", '{"question":"Supplier layout?"}')]),
            response(draft=proposal()),
        ]
        with patch("invoice_app.rag_client.RagClient.ask", side_effect=RagClientError("offline unavailable")):
            run = self.make_agent(client, advisory=RAG_ON).extract("Fictional evidence")
        self.assertIsNone(run.tool_calls[0].result)
        self.assertEqual(run.tool_calls[0].error, "Approved tool failed.")
        self.assertEqual(run.validation_issues, ())

    def test_invalid_advisory_configuration_has_a_terminal_extraction_error(self):
        with patch("invoice_app.agent_tools.RagSettings.from_environment", side_effect=RagClientError("bad timeout")):
            with self.assertRaisesRegex(InvoiceAgentError, "configuration is invalid"):
                build_invoice_agent("fictional.pdf", reading(), client=Mock(), settings=SETTINGS)

    def test_workbench_reuses_the_shared_invoice_agent_and_ocr_cache(self):
        client = Mock()
        client.responses.parse.side_effect = [
            response(calls=[tool_call("read_invoice_text", '{"page_number":1}')]), response(draft=proposal()),
            response(calls=[tool_call("read_invoice_text", '{"page_number":1}')]), response(draft=proposal()),
        ]
        builder = Mock(side_effect=lambda path, source: build_invoice_agent(
            path, source, client=client, settings=SETTINGS, rag_settings=RAG_OFF,
        ))
        functions = workbench_functions(build_invoice_agent=builder)
        draft = {"stored_path": "fictional.pdf", "reading": reading(scanned=True), "events": []}
        with patch("invoice_app.document_tools.read_invoice_page", return_value=PageReading(1, "Tesseract OCR", "alternate text")) as retry:
            functions["_extract_draft"](draft)
            second = functions["_extract_draft"](draft)
        builder.assert_called_once()
        retry.assert_called_once()
        self.assertTrue(second.tool_calls[0].cached)

    def test_workbench_retains_failed_run_tool_outcomes_and_usage(self):
        client = Mock()
        client.responses.parse.side_effect = [
            response(calls=[tool_call("read_invoice_text", '{"page_number":1}')]),
            response(calls=[tool_call("read_invoice_text", '{"page_number":1}')]),
        ]
        agent = self.make_agent(client, scanned=True)
        functions = workbench_functions(build_invoice_agent=Mock(return_value=agent))
        draft = {"stored_path": "fictional.pdf", "reading": reading(scanned=True), "events": []}
        with patch("invoice_app.document_tools.read_invoice_page", side_effect=DocumentReadError("fake OCR error")) as retry:
            with self.assertRaisesRegex(InvoiceAgentError, "no progress"):
                functions["_extract_draft"](draft)
        retry.assert_called_once()
        self.assertEqual(len(draft["events"]), 3)
        self.assertEqual(draft["events"][0]["details"]["error"], "Approved tool failed.")
        self.assertTrue(draft["events"][1]["details"]["cached"])
        self.assertEqual(draft["events"][2]["details"]["model_calls"], 2)


class NarrowToolTests(OfflineTestCase):
    def test_ocr_caches_success_and_failure_per_page(self):
        for failure in (False, True):
            with self.subTest(failure=failure):
                tool = create_ocr_retry_tool("fictional.pdf", reading(scanned=True))
                with patch("invoice_app.document_tools.read_invoice_page", return_value=PageReading(1, "Tesseract OCR", "alternate"),
                           side_effect=DocumentReadError("fake failure") if failure else None) as retry:
                    for _ in range(2):
                        if failure:
                            with self.assertRaisesRegex(DocumentReadError, "fake failure"):
                                tool.handler({"page_number": 1})
                        else:
                            self.assertEqual(tool.handler({"page_number": 1})["text"], "alternate")
                    retry.assert_called_once()

    def test_ocr_rejects_paths_bad_types_unknown_fields_and_native_pages(self):
        tool = create_ocr_retry_tool("fictional.pdf", reading(scanned=True))
        for arguments in ({"page_number": 0}, {"page_number": 2}, {"page_number": True},
                          {"page_number": "1"}, {"page_number": 1.0}, {"page_number": 1, "path": "other.pdf"}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                tool.handler(arguments)
        with self.assertRaisesRegex(ValueError, "only for scanned pages"):
            create_ocr_retry_tool("fictional.pdf", reading()).handler({"page_number": 1})

    def test_ocr_can_retry_different_scanned_pages_once_each(self):
        source = InvoiceReading(pages=[PageReading(i, "Tesseract OCR", "primary") for i in (1, 2)])
        tool = create_ocr_retry_tool("fictional.pdf", source)
        with patch("invoice_app.document_tools.read_invoice_page", side_effect=lambda path, number, **kwargs: PageReading(number, "Tesseract OCR", str(number))) as retry:
            for number in (1, 2, 1, 2):
                self.assertEqual(tool.handler({"page_number": number})["text"], str(number))
            self.assertEqual(retry.call_count, 2)

    def test_advisory_arguments_do_not_allow_other_capabilities(self):
        client = Mock()
        tool = create_rag_context_tool(client)
        for arguments in ({"question": 1}, {"question": "layout?", "sql": "SELECT"}, {"question": " "}, {}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                tool.handler(arguments)
        client.ask.assert_not_called()


class CatalogChecksTests(OfflineTestCase):
    def fake_lookups(self):
        results = {
            "find_supplier": [{"supplier_id": 2}],
            "check_duplicate": {"is_duplicate": False, "existing_invoice": None},
            "find_supplier_product_code": [PRODUCT], "find_product_by_barcode": [],
            "find_product_by_exact_name": [],
        }
        return {name: self.enterContext(patch(f"invoice_app.agent_tools.{name}", autospec=True, return_value=result))
                for name, result in results.items()}

    def test_repeated_lines_reuse_reads_but_explicit_refresh_reads_again(self):
        lookups = self.fake_lookups()
        draft = proposal()
        draft.items.append(draft.items[0].model_copy(deep=True, update={"line_number": 2}))
        first = check_invoice_catalog(draft)
        self.assertEqual([row["status"] for row in first["match_results"].values()], ["matched", "matched"])
        lookups["find_supplier"].assert_called_once()
        lookups["check_duplicate"].assert_called_once_with(2, "INV-42", settings=None)
        lookups["find_supplier_product_code"].assert_called_once_with(2, "PEN-1", settings=None)
        lookups["find_product_by_exact_name"].assert_not_called()
        self.assertEqual(sum(not call["cached"] for call in first["lookup_calls"]), 3)
        self.assertEqual(sum(call["cached"] for call in first["lookup_calls"]), 1)
        original, cached = first["lookup_calls"][-2:]
        self.assertEqual(original["started_at"], cached["started_at"])
        check_invoice_catalog(draft)
        self.assertEqual(lookups["find_supplier_product_code"].call_count, 2)

    def test_normalized_exact_names_share_one_read(self):
        lookups = self.fake_lookups()
        draft = proposal()
        draft.items[0].supplier_sku = field(None)
        draft.items.append(draft.items[0].model_copy(deep=True, update={"line_number": 2, "product_name": field("BLUE-pen")}))
        lookups["find_product_by_exact_name"].return_value = [PRODUCT]
        result = check_invoice_catalog(draft)
        lookups["find_product_by_exact_name"].assert_called_once_with("Blue Pen", settings=None)
        self.assertTrue(result["lookup_calls"][-1]["cached"])

    def test_identifier_conflict_is_preserved_and_does_not_fall_back_to_name(self):
        lookups = self.fake_lookups()
        draft = proposal()
        draft.items[0].barcode = field("4006381333931")
        lookups["find_product_by_barcode"].return_value = [{**PRODUCT, "product_id": 6}]
        result = check_invoice_catalog(draft)
        self.assertEqual(result["match_results"][1]["status"], "conflict")
        lookups["find_product_by_exact_name"].assert_not_called()

    def test_duplicate_and_catalog_errors_remain_visible(self):
        lookups = self.fake_lookups()
        lookups["check_duplicate"].return_value = {"is_duplicate": True, "existing_invoice": {"invoice_id": 9}}
        result = check_invoice_catalog(proposal())
        self.assertTrue(result["duplicate_result"]["is_duplicate"])
        lookups["check_duplicate"].side_effect = RuntimeError("fake SQL unavailable")
        result = check_invoice_catalog(proposal())
        self.assertIn("Duplicate check failed: fake SQL unavailable", result["lookup_errors"])

    def test_workbench_uses_shared_catalog_results_and_truthful_cached_events(self):
        self.fake_lookups()
        draft = {"events": []}
        invoice = proposal()
        invoice.items.append(invoice.items[0].model_copy(deep=True, update={"line_number": 2}))
        functions = workbench_functions()
        functions["_catalog_checks"](draft, invoice)
        self.assertEqual(draft["supplier_id"], 2)
        self.assertEqual(draft["match_results"][2]["status"], "matched")
        self.assertTrue(draft["events"][-1]["details"]["cached"])
        self.assertEqual(draft["events"][-1]["source"], "Cached SQL outcome")
