"""Exercise evaluation with fictional text, fake models, and mock source checks."""

from pydantic_ai.exceptions import ModelAPIError
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from evaluation import evaluate_samples as evaluation
from invoice_app.invoice_agent import build_invoice_agent
from invoice_app.invoice_models import CatalogCheck, ProductMatch
from invoice_app.document_reader import PageReading
from tests.helpers import OfflineTestCase, field, proposal, reading
from tests.test_agent import response, tool_call, fake_model
from tests.test_extraction_flow import SETTINGS, RAG_OFF


def answer():
    return {
        "file": "fictional.pdf", "supplier_name": "Example Supplies", "invoice_number": "INV-42",
        "invoice_date": "2026-11-04", "subtotal": "0.30", "tax": "0.02", "total": "0.32",
        "items": [{"product_name": "Blue Pen", "supplier_sku": "PEN-1", "barcode": None,
                   "quantity": "3", "unit_purchase_cost": "0.10"}],
    }


def catalog(*, status="matched", duplicate=False):
    return CatalogCheck(2, {"is_duplicate": duplicate}, {1: ProductMatch(status)}, [], [])


class EvaluationTests(OfflineTestCase):
    def setUp(self):
        super().setUp()
        self.reader = self.enterContext(patch("evaluation.evaluate_samples.read_invoice", return_value=reading(scanned=True)))
        self.source = self.enterContext(patch("evaluation.evaluate_samples.validate_source_file", return_value=[]))
        self.catalog = self.enterContext(patch("evaluation.evaluate_samples.check_invoice_catalog", return_value=catalog()))

    def evaluate(self, responses, *, check_catalog=False, expected=None):
        client = fake_model()
        client.reply.side_effect = responses
        record = evaluation.evaluate_invoice(
            expected or answer(), Path("fictional.pdf"), check_catalog=check_catalog,
            model=client, settings=SETTINGS, rag_settings=RAG_OFF,
        )
        return record, client

    def test_shared_capabilities_actual_retries_and_complete_tool_outcomes(self):
        self.assertIs(evaluation.build_invoice_agent, build_invoice_agent)
        with patch("evaluation.evaluate_samples.build_invoice_agent", wraps=build_invoice_agent) as builder, patch(
            "invoice_app.document_tools.read_invoice_page", return_value=PageReading(1, "Tesseract OCR", "alternate"),
        ) as retry:
            record, client = self.evaluate([
                ModelAPIError("offline-fake", "temporary"), response(calls=[tool_call("read_invoice_text", '{"page_number":1}')]),
                response(draft=proposal()),
            ])
        builder.assert_called_once()
        retry.assert_called_once()
        self.assertEqual(record["configured_tools"], ["read_invoice_text"])
        self.assertEqual(record["usage"]["model_calls"], client.reply.call_count)
        self.assertEqual(record["usage"]["model_retries"], 1)
        self.assertEqual(record["tool_calls"][0]["result"]["text"], "alternate")
        self.assertIsNotNone(record["tool_calls"][0]["started_at"])
        self.assertEqual(record["proposal"], record["raw_proposal"])
        self.assertTrue(record["score"]["complete_invoice_correct"])
        self.assertTrue(record["source_eligible"])
        self.assertIsNone(record["catalog_eligible"])
        self.assertIsNone(record["posting"]["eligible"])
        self.catalog.assert_not_called()

    def test_raw_and_normalized_proposals_are_scored_separately_from_source(self):
        draft, expected = proposal(), answer()
        draft.items[0].supplier_sku = field("4006381333931")
        expected["items"][0]["supplier_sku"] = None
        expected["items"][0]["barcode"] = "4006381333931"
        record, client = self.evaluate([response(draft=draft)], expected=expected)
        self.assertEqual(record["raw_proposal"]["items"][0]["supplier_sku"]["value"], "4006381333931")
        self.assertEqual(record["proposal"]["items"][0]["barcode"]["value"], "4006381333931")
        self.assertTrue(record["score"]["complete_invoice_correct"])

    def test_terminal_loop_error_keeps_counts_and_failed_tool_history(self):
        with patch("invoice_app.document_tools.read_invoice_page", side_effect=RuntimeError("fake OCR unavailable")) as retry:
            record, client = self.evaluate([
                response(calls=[tool_call("read_invoice_text", '{"page_number":1}')]),
                response(calls=[tool_call("read_invoice_text", '{"page_number":1}')]),
            ])
        retry.assert_called_once()
        self.assertIn("no progress", record["error"])
        self.assertEqual(record["usage"]["model_calls"], 2)
        self.assertEqual(record["usage"]["tool_executions"], 1)
        self.assertEqual(record["usage"]["tool_cache_hits"], 1)
        self.assertEqual(record["tool_calls"][1]["error"], "Approved tool failed.")
        self.assertTrue(record["tool_calls"][1]["cached"])
        self.assertIsNone(record["source_eligible"])
        self.source.assert_not_called()
        self.catalog.assert_not_called()

    def test_source_failure_is_distinct_from_correct_fields_and_catalog_readiness(self):
        self.source.return_value = ["numeric date is ambiguous"]
        record, client = self.evaluate([response(draft=proposal())], check_catalog=True)
        self.assertTrue(record["score"]["complete_invoice_correct"])
        self.assertTrue(record["field_validation_passed"])
        self.assertFalse(record["source_eligible"])
        self.assertTrue(record["catalog_eligible"])
        self.assertFalse(record["review_ready_observed"])
        self.assertFalse(record["posting"]["observed"])

    def test_catalog_states_are_observed_without_claiming_posting_eligibility(self):
        for state, duplicate, eligible in [("matched", False, True), ("unmatched", False, False),
                                            ("conflict", False, False), ("matched", True, False)]:
            with self.subTest(state=state, duplicate=duplicate):
                self.catalog.return_value = catalog(status=state, duplicate=duplicate)
                record, client = self.evaluate([response(draft=proposal())], check_catalog=True)
                self.assertIs(record["catalog_eligible"], eligible)
                self.assertIs(record["review_ready_observed"], eligible)
                self.assertIsNone(record["posting"]["eligible"])

    def test_report_and_aggregate_do_not_equate_source_passes_with_posts(self):
        record, client = self.evaluate([response(draft=proposal())])
        summary = evaluation._aggregate([record])
        self.assertEqual(summary["usage"]["model_calls"], 1)
        self.assertEqual(summary["catalog_observed"], 0)
        self.assertEqual(summary["posting_observed"], 0)
        results = {"run_utc": "fake-time", "model": "offline-fake", "rag_enabled": False,
                   "tools": ["read_invoice_text"], "summary": summary, "invoices": [record]}
        with TemporaryDirectory() as directory:
            report = Path(directory) / "report.md"
            evaluation._write_report(results, report)
            text = report.read_text(encoding="utf-8")
        self.assertIn("posting eligibility: not observed", text)
        self.assertNotIn("eligible to post", text)
        self.assertNotIn("RAG was disabled for this run", text)

    def test_rescore_creates_new_artifacts_without_reads_or_changing_saved_evidence(self):
        saved = {
            "run_utc": "historical-time", "model": "historical-model", "rag_enabled": False, "tools": [],
            "invoices": [{"file": "fictional.pdf", "ocr": {}, "error": None,
                          "validation_issues": [], "source_validation_issues": ["saved ambiguous date"],
                          "proposal": proposal().model_dump(mode="json"), "score": {}}],
        }
        with TemporaryDirectory() as directory:
            root = Path(directory)
            answers_path, input_path, output = root / "answers.json", root / "historical.json", root / "new-run"
            answers_path.write_text(json.dumps({"invoices": [answer()]}), encoding="utf-8")
            original = json.dumps(saved).encode("utf-8")
            input_path.write_bytes(original)
            argv = ["evaluate_samples", "--rescore-only", "--input-results", str(input_path), "--output-dir", str(output)]
            with patch.object(evaluation, "ANSWER_PATH", answers_path), patch("sys.argv", argv), patch(
                "evaluation.evaluate_samples.build_invoice_agent", side_effect=AssertionError("No model composition in rescore"),
            ), redirect_stdout(StringIO()):
                evaluation.main()
            self.assertEqual(input_path.read_bytes(), original)
            results = json.loads((output / "results.json").read_text(encoding="utf-8"))
            self.assertEqual(results["invoices"][0]["source_validation_issues"], ["saved ambiguous date"])
            self.assertFalse(results["invoices"][0]["source_eligible"])
            self.assertIsNone(results["summary"]["usage"])
            self.assertIn("historical evidence", results["observation_note"])
            self.assertTrue((output / "report.md").is_file())
        self.reader.assert_not_called()
        self.source.assert_not_called()
        self.catalog.assert_not_called()

    def test_existing_output_directory_is_never_overwritten(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            answers_path = root / "answers.json"
            answers_path.write_text(json.dumps({"invoices": [answer()]}), encoding="utf-8")
            with patch.object(evaluation, "ANSWER_PATH", answers_path), patch(
                "sys.argv", ["evaluate_samples", "--output-dir", str(root)],
            ), self.assertRaises(FileExistsError):
                evaluation.main()
        self.reader.assert_not_called()
