"""Shared extraction composition and deterministic, read-only catalog checks."""

from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from invoice_app.database import DatabaseSettings
from invoice_app.document_reader import InvoiceReading
from invoice_app.document_tools import create_ocr_retry_tool
from invoice_app.invoice_agent import AgentSettings, InvoiceAgentError, OpenAIInvoiceAgent, ToolCallRecord
from invoice_app.invoice_models import InvoiceProposal
from invoice_app.inventory_lookup import (
    check_duplicate, find_product_by_barcode, find_product_by_exact_name,
    find_supplier, find_supplier_product_code, normalize_product_name,
)
from invoice_app.rag_client import RagClient, RagClientError, RagSettings, create_rag_context_tool


def build_invoice_agent(
    path: str | Path, reading: InvoiceReading, *, client: Any | None = None,
    settings: AgentSettings | None = None, rag_settings: RagSettings | None = None,
) -> OpenAIInvoiceAgent:
    """Build one invoice's extraction agent, without any SQL or write tools."""

    tools = []
    if "Tesseract OCR" in reading.methods_used:
        tools.append(create_ocr_retry_tool(path, reading))
    try:
        advisory = rag_settings if rag_settings is not None else RagSettings.from_environment()
    except RagClientError as error:
        raise InvoiceAgentError(f"Supplier-context configuration is invalid: {error}") from error
    if advisory.enabled:
        tools.append(create_rag_context_tool(RagClient(advisory)))
    return OpenAIInvoiceAgent(client=client, settings=settings, tools=tuple(tools))


def check_invoice_catalog(
    proposal: InvoiceProposal, settings: DatabaseSettings | None = None,
) -> dict[str, Any]:
    """Run workbench matching in Python, caching identical reads for this pass.

    A reviewer-requested refresh starts a new pass. Approval still rechecks SQL
    inside the existing posting transaction; this cache cannot authorize a write.
    """

    cache: dict[tuple[str, str], ToolCallRecord] = {}
    calls = []

    def lookup(title, function, *arguments):
        name = function.__name__
        cache_arguments = list(arguments)
        if name == "find_product_by_exact_name":
            cache_arguments = [normalize_product_name(arguments[0])]
        key = (name, json.dumps(cache_arguments, ensure_ascii=False))
        if key in cache:
            record = replace(cache[key], cached=True)
        else:
            started = datetime.now(timezone.utc).isoformat()
            result, error = None, None
            try:
                result = function(*arguments, settings=settings)
            except Exception as exception:
                error = str(exception)
            record = ToolCallRecord(
                name=name, arguments={"values": list(arguments)}, result=result, error=error,
                started_at=started, completed_at=datetime.now(timezone.utc).isoformat(),
            )
            cache[key] = record
        calls.append({"title": title, **asdict(record)})
        return record.result, record.error

    supplier_name = (proposal.supplier_name.value or "").strip()
    supplier_id, supplier_error = None, None
    errors = []
    if supplier_name:
        suppliers, supplier_error = lookup("Find supplier", find_supplier, supplier_name)
        suppliers = suppliers or []
        if supplier_error:
            errors.append(f"Supplier lookup failed: {supplier_error}")
        elif len(suppliers) == 1:
            supplier_id = int(suppliers[0]["supplier_id"])
        elif len(suppliers) > 1:
            errors.append("Supplier name matches multiple catalog suppliers; resolve that record before approval.")

    duplicate = None
    invoice_number = (proposal.invoice_number.value or "").strip()
    if supplier_id and invoice_number:
        duplicate, error = lookup("Check processed invoice duplicate", check_duplicate, supplier_id, invoice_number)
        if error:
            errors.append(f"Duplicate check failed: {error}")

    line_results = {}
    for item in proposal.items:
        number = item.line_number
        line_errors, code_matches = [], []
        sku = (item.supplier_sku.value or "").strip()
        barcode = (item.barcode.value or "").strip()
        if sku and supplier_id:
            products, error = lookup(f"Line {number}: look up supplier SKU", find_supplier_product_code, supplier_id, sku)
            if error:
                line_errors.append(error)
            else:
                code_matches.extend(("supplier SKU", p) for p in (products or []))
        elif sku and supplier_error:
            line_errors.append(supplier_error)
        if barcode:
            products, error = lookup(f"Line {number}: look up barcode", find_product_by_barcode, barcode)
            if error:
                line_errors.append(error)
            else:
                code_matches.extend(("barcode", p) for p in (products or []))

        ids = {int(p["product_id"]) for _, p in code_matches}
        product, match_type, candidates, fields = None, None, [], []
        status = "unmatched"
        if len(ids) > 1:
            status, candidates = "conflict", [p for _, p in code_matches]
        elif ids:
            product_id = next(iter(ids))
            product = next(p for _, p in code_matches if int(p["product_id"]) == product_id)
            types = sorted({kind for kind, p in code_matches if int(p["product_id"]) == product_id})
            match_type = " + ".join(types)
            if "supplier SKU" in types:
                fields.append(f"Supplier SKU: {sku}")
            if "barcode" in types:
                fields.append(f"Barcode: {barcode}")
            status, candidates = "matched", [product]
        elif not line_errors and (item.product_name.value or "").strip():
            name = item.product_name.value.strip()
            candidates, error = lookup(f"Line {number}: exact product-name lookup", find_product_by_exact_name, name)
            candidates = candidates or []
            if error:
                line_errors.append(error)
            elif len(candidates) == 1:
                product, match_type = candidates[0], "exact product name"
                status, fields = "matched", [f"Normalized name: {name}"]
            elif len(candidates) > 1:
                status = "ambiguous"
        if line_errors:
            status = "lookup_error"
        line_results[number] = {
            "status": status, "match_type": match_type, "product": product,
            "candidates": candidates, "matching_fields": fields, "lookup_errors": line_errors,
        }

    return {
        "supplier_id": supplier_id, "duplicate_result": duplicate,
        "match_results": line_results, "lookup_errors": errors, "lookup_calls": calls,
    }
