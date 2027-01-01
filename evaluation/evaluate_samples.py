"""Compare workbench extraction with independently checked sample answers.

Run from the project folder with: python -m evaluation.evaluate_samples
New runs go under evaluation/runs/ and never overwrite the historical reports.
SQL catalog observation is opt-in; posting, quarantine, and writes are never called.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import unicodedata

from invoice_app.invoice_agent import build_invoice_agent
from invoice_app.inventory_lookup import check_invoice_catalog
from invoice_app.database import DatabaseSettings
from invoice_app.document_reader import DocumentReadError, read_invoice
from invoice_app.invoice_agent import AgentSettings, InvoiceAgentError
from invoice_app.invoice_models import InvoiceProposal
from invoice_app.rag_client import RagSettings
from invoice_app.source_validation import validate_source_file


PROJECT_DIR = Path(__file__).resolve().parent.parent
ANSWER_PATH = Path(__file__).resolve().parent / "known_answers.json"
HISTORICAL_RESULT_PATH = Path(__file__).resolve().parent / "latest_results.json"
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


def _set_eligibility(record: dict) -> None:
    """Keep source, catalog, and unobserved posting outcomes separate."""
    has_proposal = record.get("proposal") is not None and not record.get("error")
    record["field_validation_passed"] = has_proposal and not record["validation_issues"]
    record["source_eligible"] = (
        not record["source_validation_issues"]
        if has_proposal and record.get("source_validation_issues") is not None else None
    )
    record["extraction_eligible"] = record["field_validation_passed"] and record["source_eligible"] is True
    catalog = record.get("catalog")
    record["catalog_eligible"] = None
    if catalog is not None:
        record["catalog_eligible"] = (
            not catalog["lookup_errors"]
            and not (catalog["duplicate_result"] or {}).get("is_duplicate")
            and bool(catalog["match_results"])
            and all(row["status"] == "matched" for row in catalog["match_results"].values())
        )
    record["review_ready_observed"] = (
        record["extraction_eligible"] and record["catalog_eligible"]
        if record["catalog_eligible"] is not None else None
    )
    # No reviewer approval or posting transaction is attempted by this harness.
    record["posting"] = {"observed": False, "eligible": None, "status": "not_attempted"}


def evaluate_invoice(
    answer: dict, path: Path, *, check_catalog: bool = False,
    database_settings: DatabaseSettings | None = None, client=None, model=None,
    settings: AgentSettings | None = None, rag_settings: RagSettings | None = None,
) -> dict:
    """Use the same invoice-bound composition as the workbench, never posting."""
    proposal = raw_proposal = None
    validation_issues, tool_calls, capabilities = [], [], []
    usage = None
    response_id = error = error_category = configured_model = None
    ocr = {}
    try:
        reading = read_invoice(path)
        ocr = _ocr_coverage(answer, reading)
        agent = build_invoice_agent(path, reading, client=client, model=model, settings=settings, rag_settings=rag_settings)
        capabilities = list(agent.tools)
        configured_model = agent.settings.model
        run = agent.extract(reading.text)
        proposal, raw_proposal = run.proposal, run.raw_proposal
        validation_issues = list(run.validation_issues)
        response_id, tool_calls, usage = run.response_id, run.tool_calls, run.usage
    except (DocumentReadError, InvoiceAgentError) as exception:
        error = str(exception)
        cause = exception.__cause__
        error_category = type(cause or exception).__name__
        if isinstance(exception, InvoiceAgentError):
            tool_calls, usage = exception.tool_calls, exception.usage
        status_code = getattr(cause, "status_code", None)
        if status_code is not None:
            error_category += f" (HTTP {status_code})"

    record = {
        "file": answer["file"], "ocr": ocr, "model": configured_model,
        "configured_tools": capabilities, "rag_enabled": "retrieve_supplier_context" in capabilities,
        "error": error, "error_category": error_category, "response_id": response_id,
        "tool_calls": [asdict(call) for call in tool_calls], "usage": usage,
        "validation_issues": validation_issues,
        "source_validation_issues": validate_source_file(proposal, path) if proposal else None,
        "catalog": asdict(check_invoice_catalog(proposal, database_settings)) if check_catalog and proposal else None,
        "proposal": proposal.model_dump(mode="json") if proposal else None,
        "raw_proposal": raw_proposal.model_dump(mode="json") if raw_proposal else None,
        "score": _score_invoice(answer, proposal),
    }
    _set_eligibility(record)
    return record


def _aggregate(records: list[dict]) -> dict:
    totals = defaultdict(lambda: {"correct": 0, "total": 0})
    for record in records:
        for name, counts in record["score"]["fields"].items():
            totals[name]["correct"] += counts["correct"]
            totals[name]["total"] += counts["total"]
    measured_usage = [record["usage"] for record in records if record.get("usage")]
    usage = {
        name: sum(item.get(name, 0) for item in measured_usage)
        for name in ("model_calls", "model_retries", "tool_rounds", "tool_requests", "tool_executions", "tool_cache_hits", "input_tokens", "output_tokens")
    } if measured_usage else None
    catalog_calls = [call for record in records for call in (record.get("catalog") or {}).get("lookup_calls", [])]
    return {
        "fields": dict(totals), "invoice_count": len(records),
        "all_fields_correct": sum(row["correct"] for row in totals.values()),
        "all_fields_total": sum(row["total"] for row in totals.values()),
        "complete_invoices_correct": sum(record["score"]["complete_invoice_correct"] for record in records),
        "field_validation_passed": sum(record["field_validation_passed"] for record in records),
        "source_observed": sum(record["source_eligible"] is not None for record in records),
        "source_eligible": sum(record["source_eligible"] is True for record in records),
        "extraction_eligible": sum(record["extraction_eligible"] for record in records),
        "correct_invoices_source_eligible": sum(record["score"]["complete_invoice_correct"] and record["extraction_eligible"] for record in records),
        "incorrect_invoices_source_eligible": sum(not record["score"]["complete_invoice_correct"] and record["extraction_eligible"] for record in records),
        "catalog_observed": sum(record["catalog_eligible"] is not None for record in records),
        "catalog_eligible": sum(record["catalog_eligible"] is True for record in records),
        "review_ready_observed": sum(record["review_ready_observed"] is True for record in records),
        "posting_observed": 0,
        "extraction_errors": sum(bool(record["error"]) for record in records),
        "line_counts_correct": sum(record["score"]["line_count_matches"] for record in records),
        "usage_observed_invoices": len(measured_usage), "usage": usage,
        "catalog_lookup_executions": sum(not call["cached"] for call in catalog_calls),
        "catalog_lookup_cache_hits": sum(call["cached"] for call in catalog_calls),
    }


def _write_report(results: dict, report_path: Path) -> None:
    totals = results["summary"]
    lines = [
        "# Invoice extraction and read-only review evaluation", "",
        f"Run: {results['run_utc']} UTC", f"Model: `{results.get('model') or 'not observed'}`",
        f"RAG enabled: `{results.get('rag_enabled')}`",
        f"Extraction capabilities (union): {', '.join(results.get('tools', [])) or 'none'}", "",
        "Field correctness is scored against the saved known answers. Source eligibility uses independent source rules.",
        "Catalog eligibility is observed only when read-only catalog checks are explicitly requested. Unmatched rows require reviewer choices.",
        "Posting eligibility is not observed: no approval, posting, quarantine, or inventory writes are attempted.", "",
        f"Complete invoices correct: {totals['complete_invoices_correct']}/{totals['invoice_count']}",
        f"All scored fields correct: {totals['all_fields_correct']}/{totals['all_fields_total']}",
        f"Field validation passed: {totals['field_validation_passed']}",
        f"Source checks observed: {totals['source_observed']}; source eligible: {totals['source_eligible']}",
        f"Field and source checks passed: {totals['extraction_eligible']}",
        f"Correct invoices passing field/source checks: {totals['correct_invoices_source_eligible']}",
        f"Incorrect invoices passing field/source checks: {totals['incorrect_invoices_source_eligible']}",
        f"Catalog checks observed: {totals['catalog_observed']}; catalog match-ready: {totals['catalog_eligible']}",
        f"Field/source/catalog readiness observed: {totals['review_ready_observed']}",
        "Posting checks observed: 0; posting eligibility: not observed", 
        f"Extraction errors: {totals['extraction_errors']}",
        f"Measured model/tool usage ({totals['usage_observed_invoices']} invoices): {totals['usage'] or 'not recorded'}",
        f"Catalog read executions: {totals['catalog_lookup_executions']}; cache hits: {totals['catalog_lookup_cache_hits']}",
        "", "## Field accuracy", "", "| Field | Correct | Accuracy |", "| --- | ---: | ---: |",
    ]
    for name, counts in totals["fields"].items():
        correct, total = counts["correct"], counts["total"]
        lines.append(f"| {name} | {correct}/{total} | {correct / total:.1%} |")
    if results.get("observation_note"):
        lines.extend(["", results["observation_note"]])
    lines.extend(["", "## Invoice details", ""])
    for record in results["invoices"]:
        lines.extend([
            f"### {record['file']}", "",
            f"Field correct: {record['score']['complete_invoice_correct']}; source eligible: {record['source_eligible']}; catalog eligible: {record['catalog_eligible']}.",
            f"Configured tools: {record.get('configured_tools', 'historical configuration')}; usage: {record.get('usage') or 'not recorded'}.",
            "Posting: not observed.",
        ])
        if record["error"]:
            lines.append(f"Extraction error: {record['error']}")
        for issue in record["validation_issues"]:
            lines.append(f"- Field validation: {issue}")
        for issue in record.get("source_validation_issues") or []:
            lines.append(f"- Source check: {issue}")
        for mismatch in record["score"]["mismatches"]:
            lines.append(f"- {mismatch['location']} {mismatch['field']}: expected `{mismatch['expected']}`, got `{mismatch['actual']}`")
        lines.append("")
    report_path.write_text("\n".join(lines), encoding="utf-8")


def _save_results(results: dict, output_dir: Path) -> None:
    (output_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    _write_report(results, output_dir / "report.md")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-catalog", action="store_true", help="Explicitly run the workbench's read-only SQL checks; never posts.")
    parser.add_argument("--rescore-only", action="store_true", help="Rescore saved fields only; retain source/catalog observations without OCR/API/SQL calls.")
    parser.add_argument("--input-results", type=Path, default=HISTORICAL_RESULT_PATH, help="Saved results for --rescore-only.")
    parser.add_argument("--output-dir", type=Path, help="New directory for this run; must not already exist.")
    args = parser.parse_args()
    if args.rescore_only and args.check_catalog:
        parser.error("--rescore-only cannot run new catalog checks.")
    answers = json.loads(ANSWER_PATH.read_text(encoding="utf-8"))["invoices"]
    output_dir = args.output_dir or ANSWER_PATH.parent / "runs" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output_dir.mkdir(parents=True, exist_ok=False)
    if args.rescore_only:
        results = json.loads(args.input_results.read_text(encoding="utf-8"))
        records = {record["file"]: record for record in results["invoices"]}
        if set(records) != {answer["file"] for answer in answers}:
            raise ValueError("Saved proposals do not cover the current answer sheet.")
        for answer in answers:
            record = records[answer["file"]]
            proposal = InvoiceProposal.model_validate(record["proposal"]) if record["proposal"] is not None else None
            record["score"] = _score_invoice(answer, proposal)
            _set_eligibility(record)
        results["observation_note"] = "Field-only rescore: source/catalog observations and model/tool history are saved historical evidence, not newly verified results. No OCR/API/SQL calls were made."
        results["rescored_utc"] = datetime.now(timezone.utc).isoformat()
    else:
        # No harness-level retries: the adapter already owns the single failure retry.
        database_settings = DatabaseSettings.from_environment() if args.check_catalog else None
        results = {"format_version": 2, "run_utc": datetime.now(timezone.utc).isoformat(),
                   "model": None, "rag_enabled": False, "tools": [], "invoices": []}
        for index, answer in enumerate(answers, start=1):
            print(f"[{index}/{len(answers)}] {answer['file']}", flush=True)
            record = evaluate_invoice(answer, PROJECT_DIR / "sample_invoices" / answer["file"],
                                      check_catalog=args.check_catalog, database_settings=database_settings)
            results["invoices"].append(record)
            results["model"] = record["model"] or results["model"]
            results["rag_enabled"] = results["rag_enabled"] or record["rag_enabled"]
            results["tools"] = sorted(set(results["tools"]) | set(record["configured_tools"]))
            results["summary"] = _aggregate(results["invoices"])
            _save_results(results, output_dir)
    results["summary"] = _aggregate(results["invoices"])
    _save_results(results, output_dir)
    print(f"Saved new results under {output_dir}; historical artifacts were not overwritten.", flush=True)


if __name__ == "__main__":
    main()
