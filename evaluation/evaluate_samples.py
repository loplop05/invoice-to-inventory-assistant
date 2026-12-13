"""Compare the extraction-only path with independently checked sample answers.

Run from the project folder with: python -m evaluation.evaluate_samples
This module never calls invoice posting, quarantine, or inventory write services.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import unicodedata

from agent_tools import create_inventory_lookup_tools
from database import DatabaseConfigurationError, DatabaseSettings
from document_reader import DocumentReadError, read_invoice
from invoice_agent import InvoiceAgentError, OpenAIInvoiceAgent
from rag_client import RagSettings, create_rag_context_tool


PROJECT_DIR = Path(__file__).resolve().parent.parent
ANSWER_PATH = Path(__file__).resolve().parent / "known_answers.json"
RESULT_PATH = Path(__file__).resolve().parent / "latest_results.json"
REPORT_PATH = Path(__file__).resolve().parent / "latest_report.md"
HEADER_FIELDS = (
    "supplier_name",
    "invoice_number",
    "invoice_date",
    "subtotal",
    "tax",
    "total",
)
ITEM_FIELDS = (
    "product_name",
    "supplier_sku",
    "barcode",
    "quantity",
    "unit_purchase_cost",
)
DECIMAL_FIELDS = {"subtotal", "tax", "total", "quantity", "unit_purchase_cost"}


def _plain_text(value: str | None) -> str:
    normalized = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(re.findall(r"[a-z0-9]+", normalized))


def _same_value(field: str, expected: str | None, actual: str | None) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    if field in DECIMAL_FIELDS:
        try:
            return Decimal(expected) == Decimal(actual)
        except InvalidOperation:
            return False
    if field in {"supplier_name", "product_name"}:
        return _plain_text(expected) == _plain_text(actual)
    return expected.strip() == actual.strip()


def _field_value(proposal: object, field: str) -> str | None:
    evidence_field = getattr(proposal, field, None)
    return None if evidence_field is None else evidence_field.value


def _score_invoice(answer: dict, proposal: object | None) -> dict:
    predicted_items = list(getattr(proposal, "items", [])) if proposal else []
    counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"correct": 0, "total": 0}
    )
    mismatches = []

    def compare(
        field: str,
        expected: str | None,
        actual: str | None,
        location: str,
        *,
        present: bool = True,
    ) -> None:
        counts[field]["total"] += 1
        if present and _same_value(field, expected, actual):
            counts[field]["correct"] += 1
        else:
            mismatches.append(
                {"location": location, "field": field, "expected": expected, "actual": actual}
            )

    for field in HEADER_FIELDS:
        compare(
            field,
            answer[field],
            _field_value(proposal, field) if proposal else None,
            "header",
            present=proposal is not None,
        )

    for index, expected_item in enumerate(answer["items"]):
        predicted_item = predicted_items[index] if index < len(predicted_items) else None
        for field in ITEM_FIELDS:
            compare(
                field,
                expected_item[field],
                _field_value(predicted_item, field) if predicted_item else None,
                f"line {index + 1}",
                present=predicted_item is not None,
            )

    expected_count = len(answer["items"])
    count_matches = len(predicted_items) == expected_count
    return {
        "fields": dict(counts),
        "expected_line_count": expected_count,
        "actual_line_count": len(predicted_items),
        "line_count_matches": count_matches,
        "complete_invoice_correct": count_matches and not mismatches,
        "mismatches": mismatches,
    }


def _ocr_coverage(answer: dict, reading: object) -> dict:
    text = _plain_text(reading.text)
    return {
        "methods": reading.methods_used,
        "unreadable_pages": reading.unreadable_pages,
        "invoice_number_visible": _plain_text(answer["invoice_number"]) in text,
        "product_names_visible": sum(
            _plain_text(item["product_name"]) in text for item in answer["items"]
        ),
        "product_name_count": len(answer["items"]),
    }


def _build_agent() -> tuple[OpenAIInvoiceAgent, list[str], bool]:
    tools = []
    try:
        tools.extend(create_inventory_lookup_tools(DatabaseSettings.from_environment()))
    except DatabaseConfigurationError:
        pass
    rag_enabled = RagSettings.from_environment().enabled
    if rag_enabled:
        tools.append(create_rag_context_tool())
    agent = OpenAIInvoiceAgent(tools=tuple(tools))
    return agent, [tool.name for tool in tools], rag_enabled


def _aggregate(records: list[dict]) -> dict:
    totals: dict[str, dict[str, int]] = defaultdict(lambda: {"correct": 0, "total": 0})
    for record in records:
        for field, counts in record["score"]["fields"].items():
            totals[field]["correct"] += counts["correct"]
            totals[field]["total"] += counts["total"]
    return {
        "fields": dict(totals),
        "complete_invoices_correct": sum(
            record["score"]["complete_invoice_correct"] for record in records
        ),
        "line_counts_correct": sum(
            record["score"]["line_count_matches"] for record in records
        ),
        "invoice_count": len(records),
        "ocr_invoice_numbers_visible": sum(
            record["ocr"].get("invoice_number_visible", False) for record in records
        ),
        "ocr_product_names_visible": sum(
            record["ocr"].get("product_names_visible", 0) for record in records
        ),
        "ocr_product_name_count": sum(
            record["ocr"].get("product_name_count", 0) for record in records
        ),
        "unreadable_page_count": sum(
            len(record["ocr"].get("unreadable_pages", [])) for record in records
        ),
    }


def _write_report(results: dict) -> None:
    totals = results["summary"]
    lines = [
        "# Ten-invoice extraction evaluation",
        "",
        f"Run: {results['run_utc']} UTC",
        f"Model: `{results['model']}`",
        f"RAG enabled: `{results['rag_enabled']}`",
        f"Read-only tools: {', '.join(results['tools']) or 'none'}",
        "",
        "The answer sheet was checked against the sample PDFs before model runs. "
        "Names ignore case, punctuation, and spacing; codes and dates use exact text; "
        "quantities and JOD amounts use Decimal equality. Missing and extra lines "
        "fail the complete-invoice check. A blank code or tax must remain null.",
        "",
        f"Complete invoices correct: {totals['complete_invoices_correct']}/{totals['invoice_count']}",
        f"Line counts correct: {totals['line_counts_correct']}/{totals['invoice_count']}",
        f"OCR invoice numbers visible: {totals['ocr_invoice_numbers_visible']}/{totals['invoice_count']}",
        f"OCR product names visible: {totals['ocr_product_names_visible']}/{totals['ocr_product_name_count']}",
        f"Unreadable pages: {totals['unreadable_page_count']}",
        "",
        "## Field accuracy",
        "",
        "| Field | Correct | Accuracy |",
        "| --- | ---: | ---: |",
    ]
    for field, counts in totals["fields"].items():
        correct, total = counts["correct"], counts["total"]
        lines.append(f"| {field} | {correct}/{total} | {correct / total:.1%} |")

    lines.extend(["", "## Invoice details", ""])
    for record in results["invoices"]:
        score = record["score"]
        lines.append(f"### {record['file']}")
        lines.append("")
        lines.append(
            f"OCR: {', '.join(record['ocr'].get('methods', [])) or 'failed'}; "
            f"line count {score['actual_line_count']}/{score['expected_line_count']}; "
            f"validation issues {len(record['validation_issues'])}."
        )
        if record["error"]:
            lines.append(f"Extraction error: {record['error']}")
        for issue in record["validation_issues"]:
            lines.append(f"- Validation: {issue}")
        for mismatch in score["mismatches"]:
            lines.append(
                f"- {mismatch['location']} {mismatch['field']}: "
                f"expected `{mismatch['expected']}`, got `{mismatch['actual']}`"
            )
        if not record["error"] and not score["mismatches"] and score["line_count_matches"]:
            lines.append("- All scored fields matched.")
        lines.append("")

    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    answers = json.loads(ANSWER_PATH.read_text(encoding="utf-8"))["invoices"]
    agent, tool_names, rag_enabled = _build_agent()
    results = {
        "run_utc": datetime.now(timezone.utc).isoformat(),
        "model": agent.settings.model,
        "rag_enabled": rag_enabled,
        "tools": tool_names,
        "invoices": [],
    }
    for index, answer in enumerate(answers, start=1):
        file_name = answer["file"]
        print(f"[{index}/{len(answers)}] {file_name}", flush=True)
        proposal = None
        validation_issues = []
        response_id = None
        tool_calls = []
        error = None
        ocr = {}
        try:
            reading = read_invoice(PROJECT_DIR / "sample_invoices" / file_name)
            ocr = _ocr_coverage(answer, reading)
            run = agent.extract(reading.text)
            proposal = run.proposal
            validation_issues = list(run.validation_issues)
            response_id = run.response_id
            tool_calls = [record.name for record in run.tool_calls]
        except (DocumentReadError, InvoiceAgentError) as exception:
            error = str(exception)

        record = {
            "file": file_name,
            "ocr": ocr,
            "error": error,
            "response_id": response_id,
            "tool_calls": tool_calls,
            "validation_issues": validation_issues,
            "proposal": proposal.model_dump(mode="json") if proposal else None,
            "score": _score_invoice(answer, proposal),
        }
        results["invoices"].append(record)
        results["summary"] = _aggregate(results["invoices"])
        RESULT_PATH.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(
            f"  exact fields: {sum(c['correct'] for c in record['score']['fields'].values())}"
            f"/{sum(c['total'] for c in record['score']['fields'].values())}; "
            f"error: {error or 'none'}",
            flush=True,
        )

    _write_report(results)
    print(f"Saved {REPORT_PATH} and {RESULT_PATH}", flush=True)


if __name__ == "__main__":
    main()
