from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
import re
from uuid import uuid4

import streamlit as st

from invoice_app.agent_tools import create_inventory_lookup_tools
from invoice_app.database import DatabaseConfigurationError, DatabaseSettings
from invoice_app.document_reader import DocumentReadError, InvoiceReading, read_invoice
from invoice_app.document_tools import create_ocr_retry_tool
from invoice_app.invoice_agent import AgentRun, InvoiceAgentError, OpenAIInvoiceAgent
from invoice_app.invoice_models import EvidenceField, InvoiceLineProposal, InvoiceProposal
from invoice_app.invoice_posting import InvoicePostingError
from invoice_app.invoice_workflow import (
    InvoiceWorkflowError, WorkflowResult, process_extracted_invoice,
    quarantine_extracted_invoice, quarantine_failed_upload,
)
from invoice_app.inventory_lookup import (
    check_duplicate, find_product_by_barcode, find_product_by_exact_name,
    find_supplier, find_supplier_product_code,
)
from invoice_app.inventory_views import (
    InventoryViewError, load_inventory, load_invoice_details,
    load_invoice_history, search_catalog_products,
)
from invoice_app.rag_client import RagSettings, create_rag_context_tool


st.set_page_config(
    page_title="Invoice Agent Workbench",
    page_icon=":material/receipt_long:",
    layout="wide",
)


PROJECT_DIR = Path(__file__).resolve().parent
INBOX_DIR = PROJECT_DIR / "data" / "inbox"
MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _add_event(draft: dict, title: str, source: str, status: str, details: object,
               *, started_at: str | None = None, completed_at: str | None = None) -> None:
    now = _utc_now()
    draft["events"].append({
        "title": title, "source": source, "status": status, "details": details,
        "started_at": started_at or now, "completed_at": completed_at or now,
    })
    st.session_state["invoice_draft"] = draft


def _run_lookup(draft: dict, title: str, callback):
    started = _utc_now()
    try:
        result = callback()
    except Exception as error:
        _add_event(draft, title, "SQL Server request", "Failed", str(error),
                   started_at=started, completed_at=_utc_now())
        return None, str(error)
    _add_event(draft, title, "SQL Server response", "Completed", result,
               started_at=started, completed_at=_utc_now())
    return result, None


def _record_agent_tool_events(draft: dict, run: AgentRun) -> None:
    for call in run.tool_calls:
        _add_event(
            draft,
            f"Agent tool · {call.name}",
            "Invoice agent tool result",
            "Failed" if call.error else "Completed",
            {"arguments": call.arguments, "result": call.result, "error": call.error},
            started_at=call.started_at,
            completed_at=call.completed_at,
        )


def _field_text(field: EvidenceField | None) -> str:
    if field is None:
        return "—"
    value = (field.value or "").strip()
    return value if value else "—"


def _line_total(item: InvoiceLineProposal) -> str:
    try:
        total = Decimal(item.quantity.value or "") * Decimal(item.unit_purchase_cost.value or "")
    except (InvalidOperation, TypeError, ValueError):
        return "—"
    return format(total, "f")


def _header_rows(proposal: InvoiceProposal) -> list[dict[str, object]]:
    fields = (
        ("Supplier", proposal.supplier_name), ("Invoice number", proposal.invoice_number),
        ("Invoice date", proposal.invoice_date), ("Subtotal", proposal.subtotal),
        ("Tax", proposal.tax), ("Total", proposal.total),
    )
    return [{
        "Field": label,
        "Extracted value": _field_text(field),
        "Page": field.page if field is not None else None,
        "Source evidence": field.evidence or "—" if field is not None else "—",
    } for label, field in fields]


def _line_validation_issues(issues: tuple[str, ...], number: int) -> list[str]:
    pattern = re.compile(rf"\bline\s+{number}\b", re.IGNORECASE)
    return [issue for issue in issues if pattern.search(issue)]


def _catalog_label(product: dict) -> str:
    name = product.get("product_name") or product.get("Product")
    sku = product.get("internal_sku") or product.get("Internal SKU")
    return f"{name} · {sku}"


def _catalog_checks(draft: dict, proposal: InvoiceProposal) -> None:
    supplier_name = (proposal.supplier_name.value or "").strip()
    supplier_id = None
    supplier_error = None
    suppliers = []
    if supplier_name:
        suppliers, supplier_error = _run_lookup(
            draft, "Find supplier", lambda: find_supplier(supplier_name)
        )
        suppliers = suppliers or []
        if supplier_error:
            draft["lookup_errors"].append(f"Supplier lookup failed: {supplier_error}")
        elif len(suppliers) == 1:
            supplier_id = int(suppliers[0]["supplier_id"])
        elif len(suppliers) > 1:
            draft["lookup_errors"].append(
                "Supplier name matches multiple catalog suppliers; resolve that record before approval."
            )

    duplicate = None
    invoice_number = (proposal.invoice_number.value or "").strip()
    if supplier_id and invoice_number:
        duplicate, error = _run_lookup(
            draft, "Check processed invoice duplicate",
            lambda: check_duplicate(supplier_id, invoice_number),
        )
        if error:
            draft["lookup_errors"].append(f"Duplicate check failed: {error}")

    line_results = {}
    for item in proposal.items:
        number = item.line_number
        errors, code_matches = [], []
        sku = (item.supplier_sku.value or "").strip()
        barcode = (item.barcode.value or "").strip()
        if sku and supplier_id:
            products, error = _run_lookup(
                draft, f"Line {number}: look up supplier SKU",
                lambda: find_supplier_product_code(supplier_id, sku),
            )
            if error:
                errors.append(error)
            else:
                code_matches.extend(("supplier SKU", p) for p in (products or []))
        elif sku and supplier_error:
            errors.append(supplier_error)
        if barcode:
            products, error = _run_lookup(
                draft, f"Line {number}: look up barcode",
                lambda: find_product_by_barcode(barcode),
            )
            if error:
                errors.append(error)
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
        elif not errors and (item.product_name.value or "").strip():
            name = item.product_name.value.strip()
            candidates, error = _run_lookup(
                draft, f"Line {number}: exact product-name lookup",
                lambda: find_product_by_exact_name(name),
            )
            candidates = candidates or []
            if error:
                errors.append(error)
            elif len(candidates) == 1:
                product, match_type = candidates[0], "exact product name"
                status, fields = "matched", [f"Normalized name: {name}"]
            elif len(candidates) > 1:
                status = "ambiguous"
        if errors:
            status = "lookup_error"
        line_results[number] = {
            "status": status, "match_type": match_type, "product": product,
            "candidates": candidates, "matching_fields": fields, "lookup_errors": errors,
        }

    draft["supplier_id"] = supplier_id
    draft["duplicate_result"] = duplicate
    draft["match_results"] = line_results
    st.session_state["invoice_draft"] = draft


def _build_invoice_agent(path: Path, reading: InvoiceReading) -> OpenAIInvoiceAgent:
    tools = [create_ocr_retry_tool(path, reading)]
    tools.extend(create_inventory_tools_if_configured())
    if RagSettings.from_environment().enabled:
        tools.append(create_rag_context_tool())
    return OpenAIInvoiceAgent(tools=tuple(tools))


def create_inventory_tools_if_configured() -> tuple:
    try:
        settings = DatabaseSettings.from_environment()
    except DatabaseConfigurationError:
        return ()
    return create_inventory_lookup_tools(settings)


def _start_invoice_review(uploaded_file, content: bytes, signature: str) -> None:
    original_name = Path(uploaded_file.name.replace("\\", "/")).name
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", original_name).strip("._") or "invoice"
    if Path(safe_name).suffix.lower() not in ALLOWED_EXTENSIONS:
        st.error("This file type is not supported.")
        return
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    stored_name = f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}_{safe_name}"
    stored_path = INBOX_DIR / stored_name
    stored_path.write_bytes(content)
    draft = {
        "signature": signature, "file_key": uuid4().hex[:10],
        "original_name": uploaded_file.name, "stored_name": stored_name,
        "stored_path": str(stored_path), "reading": None, "read_error": None,
        "agent_run": None, "agent_error": None, "workflow_result": None,
        "workflow_error": None, "events": [], "lookup_errors": [],
        "match_results": {}, "selected_products": {}, "selected_product_details": {},
        "new_product_lines": [], "catalog_search_results": {}, "supplier_id": None,
        "duplicate_result": None, "posting_in_progress": False,
    }
    st.session_state["invoice_draft"] = draft
    _add_event(draft, "Invoice file saved", "Upload request", "Completed",
               {"file_name": original_name, "size_bytes": len(content), "stored_name": stored_name})

    started = _utc_now()
    try:
        with st.spinner("Reading invoice pages…"):
            reading = read_invoice(stored_path)
        draft["reading"] = reading
        _add_event(draft, "Read invoice text", "Document reader response", "Completed",
                   {"methods": list(reading.methods_used), "pages": len(reading.pages),
                    "unreadable_pages": list(reading.unreadable_pages)},
                   started_at=started, completed_at=_utc_now())
    except DocumentReadError as error:
        draft["read_error"] = str(error)
        _add_event(draft, "Read invoice text", "Document reader response", "Failed",
                   str(error), started_at=started, completed_at=_utc_now())
        _quarantine_failed_draft(draft, f"Document reading failed: {error}")
        return

    started = _utc_now()
    try:
        with st.spinner("Extracting invoice fields…"):
            agent_run = _build_invoice_agent(stored_path, reading).extract(reading.text)
        draft["agent_run"] = agent_run
        _add_event(draft, "Extract invoice fields", "OpenAI Responses API response", "Completed",
                   {"response_id": agent_run.response_id, "tool_calls": len(agent_run.tool_calls),
                    "validation_issues": list(agent_run.validation_issues)},
                   started_at=started, completed_at=_utc_now())
        _record_agent_tool_events(draft, agent_run)
    except InvoiceAgentError as error:
        draft["agent_error"] = str(error)
        _add_event(draft, "Extract invoice fields", "OpenAI Responses API response", "Failed",
                   str(error), started_at=started, completed_at=_utc_now())
        _quarantine_failed_draft(draft, f"AI extraction failed: {error}")
        return
    _catalog_checks(draft, agent_run.proposal)


def _quarantine_failed_draft(draft: dict, issue: str) -> None:
    started = _utc_now()
    try:
        result = quarantine_failed_upload(
            draft["stored_path"], original_file_name=draft["original_name"], issue=issue
        )
        draft["workflow_result"] = result
        _add_event(draft, "Quarantine unreadable invoice", "Quarantine workflow response",
                   result.status, {"invoice_id": result.invoice_id, "issues": list(result.issues)},
                   started_at=started, completed_at=_utc_now())
    except InvoiceWorkflowError as error:
        draft["workflow_error"] = str(error)
        _add_event(draft, "Quarantine unreadable invoice", "Quarantine workflow response",
                   "Failed", str(error), started_at=started, completed_at=_utc_now())


def _retry_extraction(draft: dict) -> None:
    reading = draft.get("reading")
    if reading is None or not Path(draft["stored_path"]).is_file():
        st.error("The invoice file is no longer available in the inbox. Upload it again to retry.")
        return
    started = _utc_now()
    try:
        with st.spinner("Retrying invoice extraction…"):
            run = _build_invoice_agent(Path(draft["stored_path"]), reading).extract(reading.text)
        _reset_line_choices(draft, "A new extraction proposal replaced the previous line set.")
        draft["agent_run"], draft["agent_error"], draft["lookup_errors"] = run, None, []
        _add_event(draft, "Retry invoice extraction", "OpenAI Responses API response", "Completed",
                   {"response_id": run.response_id, "tool_calls": len(run.tool_calls),
                    "validation_issues": list(run.validation_issues)},
                   started_at=started, completed_at=_utc_now())
        _record_agent_tool_events(draft, run)
        _catalog_checks(draft, run.proposal)
    except InvoiceAgentError as error:
        draft["agent_error"] = str(error)
        _add_event(draft, "Retry invoice extraction", "OpenAI Responses API response", "Failed",
                   str(error), started_at=started, completed_at=_utc_now())


def _reset_line_choices(draft: dict, reason: str) -> None:
    previous_count = len(draft["selected_products"]) + len(draft["new_product_lines"])
    draft["selected_products"] = {}
    draft["selected_product_details"] = {}
    draft["new_product_lines"] = []
    draft["catalog_search_results"] = {}
    if previous_count:
        _add_event(
            draft, "Clear line choices after extraction change", "Review state",
            "Recorded", {"cleared_choices": previous_count, "reason": reason},
        )


def _retry_failed_upload(draft: dict) -> None:
    path = Path(draft["stored_path"])
    if not path.is_file():
        st.error("The invoice file is no longer available in the inbox. Upload it again to retry.")
        return
    draft["workflow_error"] = None
    draft["read_error"] = None
    draft["agent_error"] = None
    started = _utc_now()
    try:
        with st.spinner("Retrying invoice reading…"):
            reading = read_invoice(path)
        draft["reading"] = reading
        _add_event(
            draft, "Retry invoice reading", "Document reader response", "Completed",
            {"methods": list(reading.methods_used), "pages": len(reading.pages),
             "unreadable_pages": list(reading.unreadable_pages)},
            started_at=started, completed_at=_utc_now(),
        )
    except DocumentReadError as error:
        draft["read_error"] = str(error)
        _add_event(draft, "Retry invoice reading", "Document reader response", "Failed",
                   str(error), started_at=started, completed_at=_utc_now())
        _quarantine_failed_draft(draft, f"Document reading failed: {error}")
        return

    started = _utc_now()
    try:
        with st.spinner("Retrying invoice extraction…"):
            run = _build_invoice_agent(path, reading).extract(reading.text)
        _reset_line_choices(draft, "A retried extraction replaced the previous proposal.")
        draft["agent_run"] = run
        draft["lookup_errors"] = []
        _add_event(
            draft, "Retry invoice extraction", "OpenAI Responses API response", "Completed",
            {"response_id": run.response_id, "tool_calls": len(run.tool_calls),
             "validation_issues": list(run.validation_issues)},
            started_at=started, completed_at=_utc_now(),
        )
        _record_agent_tool_events(draft, run)
        _catalog_checks(draft, run.proposal)
    except InvoiceAgentError as error:
        draft["agent_error"] = str(error)
        _add_event(draft, "Retry invoice extraction", "OpenAI Responses API response", "Failed",
                   str(error), started_at=started, completed_at=_utc_now())
        _quarantine_failed_draft(draft, f"AI extraction failed: {error}")


def _retry_catalog_checks(draft: dict) -> None:
    run = draft.get("agent_run")
    if run is not None:
        draft["lookup_errors"] = []
        _catalog_checks(draft, run.proposal)


def _resolve_line(draft: dict, number: int, product: dict) -> None:
    product_id = int(product["Product ID"])
    draft["selected_products"][number] = product_id
    draft["selected_product_details"][number] = product
    draft["new_product_lines"] = [n for n in draft["new_product_lines"] if n != number]
    _add_event(draft, f"Line {number}: catalog item selected", "Reviewer action", "Recorded",
               {"product_id": product_id, "internal_sku": product["Internal SKU"],
                "product_name": product["Product"]})


def _render_line_mapping(draft: dict, item: InvoiceLineProposal, match: dict) -> None:
    number = item.line_number
    key = f"{draft['file_key']}_{number}"
    manual = draft["selected_product_details"].get(number)
    create_new = number in draft["new_product_lines"]

    if manual:
        st.badge("Reviewer selected", color="blue", icon=":material/person_check:")
        st.write(_catalog_label({"product_name": manual["Product"], "internal_sku": manual["Internal SKU"]}))
    elif create_new:
        st.badge("New product on approval", color="orange", icon=":material/add_box:")
        st.write(f"New catalog name from invoice: **{_field_text(item.product_name)}**")
    elif match["status"] == "matched":
        st.badge(f"Matched by {match['match_type']}", color="green", icon=":material/check_circle:")
        st.write(_catalog_label(match["product"]))
    elif match["status"] == "ambiguous":
        st.badge("Needs mapping · multiple exact names", color="orange", icon=":material/warning:")
    elif match["status"] == "conflict":
        st.badge("Conflicting identifiers", color="red", icon=":material/error:")
    elif match["status"] == "lookup_error":
        st.badge("Catalog lookup failed", color="red", icon=":material/error:")
    else:
        st.badge("Needs mapping", color="orange", icon=":material/pending:")

    st.markdown("**Match evidence**")
    st.write({
        "Invoice description": _field_text(item.product_name),
        "Supplier SKU": _field_text(item.supplier_sku),
        "Barcode": _field_text(item.barcode),
        "Catalog matching fields": match["matching_fields"] or "No exact code or name match",
    })
    if match["product"]:
        st.caption(
            f"Catalog lookup matched on {match['match_type']}; "
            f"Product ID {match['product']['product_id']}."
        )
    elif match["candidates"]:
        st.dataframe(
            [{
                "Product ID": product["product_id"],
                "Product": product["product_name"],
                "Internal SKU": product["internal_sku"],
                "Barcode": product.get("barcode") or "—",
            } for product in match["candidates"]],
            hide_index=True, width="stretch",
            alt=f"Catalog candidates returned for invoice line {number}",
        )
    for error in match["lookup_errors"]:
        st.error(error)

    may_change_name_match = (
        match["status"] == "matched" and match["match_type"] == "exact product name"
    )
    if match["status"] in {"unmatched", "ambiguous"} or may_change_name_match:
        if not create_new:
            with st.form(f"catalog_search_{key}", border=False):
                query = st.text_input(
                    f"Search catalog for line {number}",
                    placeholder="Enter a product name, internal SKU, or barcode",
                    key=f"catalog_query_{key}",
                )
                searched = st.form_submit_button("Search catalog", icon=":material/search:")
            if searched:
                if len(query.strip()) < 2:
                    st.warning("Enter at least two characters to search the catalog.")
                else:
                    started = _utc_now()
                    try:
                        with st.spinner("Searching the SQL catalog…"):
                            results = search_catalog_products(query)
                        draft["catalog_search_results"][number] = results
                        _add_event(
                            draft, f"Line {number}: search catalog", "SQL Server response", "Completed",
                            {"query": query, "result_count": len(results), "results": results},
                            started_at=started, completed_at=_utc_now(),
                        )
                    except InventoryViewError as error:
                        draft["catalog_search_results"][number] = []
                        _add_event(
                            draft, f"Line {number}: search catalog", "SQL Server response", "Failed",
                            str(error), started_at=started, completed_at=_utc_now(),
                        )
                        st.error(str(error))
            results = draft["catalog_search_results"].get(number, [])
            invoice_barcode = (item.barcode.value or "").strip()
            if invoice_barcode:
                results = [row for row in results if row["Barcode"] in {"—", invoice_barcode}]
            if results:
                by_id = {int(row["Product ID"]): row for row in results}
                selected_id = st.selectbox(
                    f"Catalog result for line {number}",
                    options=list(by_id),
                    index=None,
                    format_func=lambda pid: f"{by_id[pid]['Product']} · {by_id[pid]['Internal SKU']}",
                    key=f"catalog_choice_{key}",
                )
                if st.button("Use selected catalog item", key=f"use_catalog_{key}",
                             disabled=selected_id is None):
                    _resolve_line(draft, number, by_id[selected_id])
                    st.rerun()
            elif number in draft["catalog_search_results"]:
                st.caption("No active search result has a compatible barcode for this invoice line.")

    if match["status"] == "conflict":
        st.error(
            "The supplier SKU and barcode resolve to different catalog products. "
            "This review screen cannot edit catalog identifiers. Correct the catalog "
            "record, then retry the catalog checks."
        )

    if match["status"] == "unmatched" and not manual and not create_new:
        st.caption("No exact code or name match was returned. Map an existing item or create one from this description.")
        if st.button("Create new product on approval", key=f"create_new_{key}",
                     icon=":material/add:"):
            draft["new_product_lines"].append(number)
            _add_event(draft, f"Line {number}: new product requested", "Reviewer action", "Recorded",
                       {"invoice_description": _field_text(item.product_name)})
            st.rerun()
    if manual or create_new:
        if st.button("Clear reviewer choice", key=f"clear_choice_{key}"):
            draft["selected_products"].pop(number, None)
            draft["selected_product_details"].pop(number, None)
            draft["new_product_lines"] = [n for n in draft["new_product_lines"] if n != number]
            _add_event(draft, f"Line {number}: reviewer choice cleared",
                       "Reviewer action", "Recorded", {})
            st.rerun()


def _render_line_review(draft: dict, run: AgentRun) -> None:
    proposal, issues = run.proposal, run.validation_issues
    rows = []
    for item in proposal.items:
        match = draft["match_results"].get(item.line_number, {})
        selected = draft["selected_product_details"].get(item.line_number)
        new_product = item.line_number in draft["new_product_lines"]
        if selected:
            suggested, status = f"{selected['Product']} · {selected['Internal SKU']} (reviewer selection)", "Reviewer selected"
        elif new_product:
            suggested, status = f"New product from: {_field_text(item.product_name)}", "New product on approval"
        elif match.get("product"):
            suggested, status = _catalog_label(match["product"]), f"Matched by {match['match_type']}"
        elif match.get("status") == "conflict":
            suggested, status = "Conflicting catalog products", "Identifier conflict"
        elif match.get("status") == "ambiguous":
            suggested, status = "Multiple exact-name results", "Needs mapping"
        elif match.get("status") == "lookup_error":
            suggested, status = "Catalog unavailable", "Lookup error"
        else:
            suggested, status = "No exact catalog match", "Needs mapping"
        line_issues = _line_validation_issues(issues, item.line_number)
        rows.append({
            "Line": item.line_number,
            "Extracted description": _field_text(item.product_name),
            "Quantity": _field_text(item.quantity),
            "Unit price (JOD)": _field_text(item.unit_purchase_cost),
            "Total (JOD)": _line_total(item),
            "Suggested catalog match": suggested,
            "Match status": status,
            "Validation": "Review required" if line_issues else "Passed",
        })

    st.dataframe(
        rows, hide_index=True, width="stretch",
        alt="Invoice lines with extracted amounts, catalog matches, and validation status",
        column_config={
            "Extracted description": st.column_config.TextColumn(width="large"),
            "Suggested catalog match": st.column_config.TextColumn(width="large"),
        },
    )
    for item in proposal.items:
        match = draft["match_results"].get(item.line_number, {
            "status": "lookup_error", "match_type": None, "product": None,
            "candidates": [], "matching_fields": [],
            "lookup_errors": ["Catalog checks are not available."],
        })
        line_issues = _line_validation_issues(issues, item.line_number)
        needs_attention = (
            match["status"] != "matched"
            and item.line_number not in draft["selected_products"]
            and item.line_number not in draft["new_product_lines"]
        )
        with st.expander(f"Line {item.line_number} · {_field_text(item.product_name)}",
                         expanded=needs_attention):
            left, right = st.columns([3, 2])
            with left:
                st.write({
                    "Quantity": _field_text(item.quantity),
                    "Unit price": _field_text(item.unit_purchase_cost),
                    "Line total": _line_total(item),
                    "Supplier SKU": _field_text(item.supplier_sku),
                    "Barcode": _field_text(item.barcode),
                })
                for label, field in (
                    ("Description", item.product_name), ("Supplier SKU", item.supplier_sku),
                    ("Barcode", item.barcode), ("Quantity", item.quantity),
                    ("Unit price", item.unit_purchase_cost),
                ):
                    if field.evidence:
                        st.caption(f"{label} evidence · page {field.page or 'unknown'}: {field.evidence}")
                for issue in line_issues:
                    st.warning(issue)
            with right:
                _render_line_mapping(draft, item, match)


def _draft_posting_ready(draft: dict, run: AgentRun) -> bool:
    if (run.validation_issues or draft["lookup_errors"] or draft["posting_in_progress"]
            or not Path(draft["stored_path"]).is_file()):
        return False
    if (draft.get("duplicate_result") or {}).get("is_duplicate"):
        return False
    for item in run.proposal.items:
        match = draft["match_results"].get(item.line_number, {})
        if match.get("status") in {"conflict", "lookup_error", "ambiguous"}:
            if item.line_number not in draft["selected_products"]:
                return False
        if not (
            match.get("status") == "matched"
            or item.line_number in draft["selected_products"]
            or item.line_number in draft["new_product_lines"]
        ):
            return False
    return True


def _approve_invoice(draft: dict, *, record_duplicate: bool = False) -> None:
    if draft.get("posting_in_progress") or draft.get("workflow_result") is not None:
        return
    run = draft.get("agent_run")
    ready = _draft_posting_ready(draft, run) if run is not None else False
    is_duplicate = (draft.get("duplicate_result") or {}).get("is_duplicate")
    duplicate_ok = record_duplicate and is_duplicate and run is not None \
        and not run.validation_issues and not draft["lookup_errors"]
    if run is None or (not ready and not duplicate_ok):
        return
    started = _utc_now()
    draft["posting_in_progress"] = True
    st.session_state["invoice_draft"] = draft
    try:
        with st.spinner("Posting the approved invoice in one SQL transaction…"):
            result = process_extracted_invoice(
                draft["stored_path"], original_file_name=draft["original_name"],
                agent_run=run, selected_products=draft["selected_products"],
                create_new_line_numbers=tuple(draft["new_product_lines"]),
            )
        draft["workflow_result"], draft["workflow_error"] = result, None
        _add_event(draft, "Approve and post invoice", "Invoice workflow response", result.status,
                   {
                       "invoice_id": result.invoice_id,
                       "duplicate_of_invoice_id": result.duplicate_of_invoice_id,
                       "line_count": result.line_count,
                       "created_internal_skus": list(result.created_internal_skus),
                       "issues": list(result.issues),
                   }, started_at=started, completed_at=_utc_now())
        if result.invoice_id is not None:
            try:
                lines, issues = load_invoice_details(result.invoice_id)
                draft["posted_lines"], draft["posted_issues"] = lines, issues
                _add_event(draft, "Load committed invoice details", "SQL Server response",
                           "Completed", {"line_count": len(lines), "issue_count": len(issues)})
            except InventoryViewError as error:
                draft["posted_details_error"] = str(error)
                _add_event(draft, "Load committed invoice details", "SQL Server response",
                           "Failed", str(error))
    except (InvoiceWorkflowError, InvoicePostingError) as error:
        draft["workflow_error"] = str(error)
        completed_result = getattr(error, "result", None)
        if completed_result is not None:
            draft["workflow_result"] = completed_result
            _add_event(
                draft, "Approve and post invoice", "Invoice workflow response",
                completed_result.status,
                {"invoice_id": completed_result.invoice_id,
                 "line_count": completed_result.line_count,
                 "created_internal_skus": list(completed_result.created_internal_skus),
                 "run_history_error": str(error)},
                started_at=started, completed_at=_utc_now(),
            )
            if completed_result.invoice_id is not None:
                try:
                    lines, issues = load_invoice_details(completed_result.invoice_id)
                    draft["posted_lines"], draft["posted_issues"] = lines, issues
                except InventoryViewError as detail_error:
                    draft["posted_details_error"] = str(detail_error)
        else:
            _add_event(draft, "Approve and post invoice", "Invoice workflow response", "Failed",
                       str(error), started_at=started, completed_at=_utc_now())
    finally:
        draft["posting_in_progress"] = False
        st.session_state["invoice_draft"] = draft


def _quarantine_draft(draft: dict, reason: str) -> None:
    run = draft.get("agent_run")
    if run is None:
        return
    started = _utc_now()
    try:
        result = quarantine_extracted_invoice(
            draft["stored_path"], original_file_name=draft["original_name"],
            agent_run=run, issue=reason,
        )
        draft["workflow_result"] = result
        _add_event(draft, "Quarantine whole invoice", "Quarantine workflow response",
                   result.status, {"invoice_id": result.invoice_id, "issues": list(result.issues)},
                   started_at=started, completed_at=_utc_now())
    except InvoiceWorkflowError as error:
        draft["workflow_error"] = str(error)
        completed_result = getattr(error, "result", None)
        if completed_result is not None:
            draft["workflow_result"] = completed_result
            _add_event(
                draft, "Quarantine whole invoice", "Quarantine workflow response",
                completed_result.status,
                {"invoice_id": completed_result.invoice_id,
                 "issue_count": len(completed_result.issues),
                 "run_history_error": str(error)},
                started_at=started, completed_at=_utc_now(),
            )
        else:
            _add_event(draft, "Quarantine whole invoice", "Quarantine workflow response",
                       "Failed", str(error), started_at=started, completed_at=_utc_now())


def _render_timeline(draft: dict) -> None:
    events = list(draft["events"])
    st.subheader("Agent activity")
    st.caption("Recorded request and response events only. Times are UTC; no hidden agent steps are inferred.")
    if not events:
        st.info("No activity has been recorded for this invoice yet.")
        return
    events.sort(key=lambda event: event.get("started_at") or event.get("completed_at") or "")
    for event in events:
        with st.expander(f"{event['title']} · {event['status']}", expanded=False):
            st.caption(
                f"{event.get('source', 'Application event')} · "
                f"{event.get('started_at') or 'timestamp not available'} → "
                f"{event.get('completed_at') or 'timestamp not available'} UTC"
            )
            details = event.get("details")
            if isinstance(details, (dict, list, tuple)):
                st.json(details)
            elif details:
                st.write(details)


def _render_source_text(reading: InvoiceReading | None) -> None:
    st.subheader("Extracted source text")
    if reading is None:
        st.info("Text extraction has not completed.")
        return
    st.caption("This is the text given to the agent. Invoice content is evidence, not instructions.")
    st.write(f"Reading methods: {', '.join(reading.methods_used)}")
    if reading.unreadable_pages:
        pages = ", ".join(str(page) for page in reading.unreadable_pages)
        st.warning(f"No text was recognized on page(s) {pages}.")
    for page in reading.pages:
        with st.expander(f"Page {page.page_number} · {page.method}",
                         expanded=page.page_number == 1):
            st.text_area(
                f"Extracted text from page {page.page_number}",
                value=page.text, height=260, disabled=True,
                key=f"page_text_{page.page_number}_{sha256(page.text.encode('utf-8')).hexdigest()[:8]}",
            )


def _render_posting_result(draft: dict) -> None:
    result: WorkflowResult | None = draft.get("workflow_result")
    if result is None:
        if draft.get("workflow_error"):
            st.error(f"The backend did not return a confirmed workflow result: {draft['workflow_error']}")
        return
    if result.status == "Processed":
        st.success(f"Invoice posted successfully · invoice ID {result.invoice_id} · {result.line_count} line(s).")
        if result.created_internal_skus:
            st.write("New catalog items created: " + ", ".join(result.created_internal_skus))
        if draft.get("posted_lines"):
            st.dataframe(
                draft["posted_lines"], hide_index=True, width="stretch",
                alt="Invoice lines committed to inventory with quantities and catalog identifiers",
            )
        elif draft.get("posted_details_error"):
            st.warning(f"Posting succeeded, but committed line details could not be loaded: {draft['posted_details_error']}")
    elif result.status == "Duplicate":
        st.info(
            f"Duplicate recorded as invoice {result.invoice_id}; it points to processed "
            f"invoice {result.duplicate_of_invoice_id}. No inventory quantities changed."
        )
    elif result.status == "Quarantined":
        st.warning(f"Invoice quarantined as invoice {result.invoice_id}. No inventory quantities changed.")
        for issue in result.issues:
            st.write(f"• {issue}")
    else:
        st.error(result.message)


def _render_workbench(draft: dict | None) -> None:
    st.title("Invoice Agent Workbench", icon=":material/receipt_long:")
    st.caption("Review extracted evidence and catalog decisions before inventory changes are approved.")

    with st.container(border=True):
        st.subheader("Upload invoice")
        uploaded = st.file_uploader(
            "Choose a digital PDF, scanned PDF, or invoice photo",
            type=["pdf", "png", "jpg", "jpeg"],
            help="Supported formats: PDF, PNG, JPG, JPEG. Maximum size: 25 MB.",
        )
        if uploaded is not None:
            content = uploaded.getvalue()
            signature = sha256(content).hexdigest()
            st.caption(f"{uploaded.name} · {len(content) / 1024:.0f} KB")
            same_file = draft is not None and draft.get("signature") == signature
            same_file_open = (
                same_file
                and draft.get("workflow_result") is None
                and not draft.get("workflow_error")
            )
            retry_same_failed_file = (
                same_file
                and bool(draft.get("workflow_error"))
                and draft.get("workflow_result") is None
            )
            active = (
                draft is not None
                and draft.get("workflow_result") is None
                and Path(draft["stored_path"]).is_file()
            )
            if len(content) > MAX_FILE_SIZE_BYTES:
                st.error("This file is larger than 25 MB. Choose a smaller invoice file.")
            elif active and not same_file_open and not retry_same_failed_file:
                st.warning("Finish or quarantine the invoice already open before starting another.")
            elif same_file_open:
                st.caption("This file is already loaded below; use its review actions instead of extracting it again.")
            elif retry_same_failed_file:
                if st.button("Retry reading and extraction", key="retry_failed_upload",
                             icon=":material/refresh:"):
                    _retry_failed_upload(draft)
                    st.rerun()
            elif st.button(
                "Read and extract invoice", type="primary",
                icon=":material/upload_file:", key="read_extract_invoice",
            ):
                _start_invoice_review(uploaded, content, signature)
                st.rerun()
        else:
            st.caption("Upload a PDF or image to begin a review draft.")

    if draft is None:
        st.info("No invoice is open. Upload one above to see its details, extracted text, and review workspace.")
        return

    with st.container(border=True):
        st.caption(f"Reviewing **{draft['original_name']}** · {draft['stored_name']}")
        _render_posting_result(draft)
        if draft.get("read_error"):
            st.error(f"Invoice text could not be read: {draft['read_error']}")
        if draft.get("agent_error"):
            st.error(f"Invoice extraction did not complete: {draft['agent_error']}")

        run: AgentRun | None = draft.get("agent_run")
        reading: InvoiceReading | None = draft.get("reading")
        if run is None:
            if draft.get("workflow_error"):
                st.caption("The file remains in the inbox because quarantine did not complete.")
                if uploaded is None and st.button(
                    "Retry reading and extraction",
                    key="retry_failed_upload_in_review",
                    icon=":material/refresh:",
                ):
                    _retry_failed_upload(draft)
                    st.rerun()
            _render_source_text(reading)
            _render_timeline(draft)
            return

        proposal = run.proposal
        columns = st.columns(4)
        columns[0].metric("Supplier", _field_text(proposal.supplier_name))
        columns[1].metric("Invoice", _field_text(proposal.invoice_number))
        columns[2].metric("Lines", len(proposal.items))
        columns[3].metric("Field validation", "Passed" if not run.validation_issues else "Needs attention")

        duplicate = draft.get("duplicate_result") or {}
        if duplicate.get("is_duplicate"):
            existing = duplicate.get("existing_invoice") or {}
            st.warning(
                f"Already processed as invoice {existing.get('invoice_id')}. "
                "The posting service will skip it without changing stock."
            )
        if run.validation_issues:
            st.warning("Validation needs attention before approval. Retry extraction or quarantine the whole invoice.")
            for issue in run.validation_issues:
                st.write(f"• {issue}")
            if st.button("Retry extraction", key="retry_extraction", icon=":material/refresh:"):
                _retry_extraction(draft)
                st.rerun()
        catalog_checks_need_retry = bool(draft["lookup_errors"]) or any(
            result.get("status") in {"conflict", "lookup_error"}
            for result in draft["match_results"].values()
        )
        if draft["lookup_errors"]:
            for error in dict.fromkeys(draft["lookup_errors"]):
                st.error(error)
        if catalog_checks_need_retry:
            if st.button("Retry catalog checks", key="retry_catalog_checks", icon=":material/refresh:"):
                _retry_catalog_checks(draft)
                st.rerun()

        if draft.get("workflow_error"):
            st.error(f"Workflow response: {draft['workflow_error']}")

        invoice_col, review_col = st.columns([2, 3])
        with invoice_col:
            st.subheader("Invoice details")
            st.dataframe(
                _header_rows(proposal), hide_index=True, width="stretch",
                alt="Extracted invoice header values and their source evidence",
            )
            _render_source_text(reading)
            with st.expander("Structured extraction JSON"):
                st.json(proposal.model_dump(mode="json"))

        with review_col:
            st.subheader("Line review")
            matched = sum(
                1 for item in proposal.items
                if draft["match_results"].get(item.line_number, {}).get("status") == "matched"
            )
            resolved = len(draft["selected_products"]) + len(draft["new_product_lines"])
            needs_mapping = sum(
                1 for item in proposal.items
                if draft["match_results"].get(item.line_number, {}).get("status") != "matched"
                and item.line_number not in draft["selected_products"]
                and item.line_number not in draft["new_product_lines"]
            )
            st.caption(f"SQL matched: {matched} · reviewer resolved: {resolved} · needs mapping: {needs_mapping}")
            _render_line_review(draft, run)

            ready = _draft_posting_ready(draft, run)
            if draft.get("workflow_result"):
                st.caption(f"Terminal backend status: {draft['workflow_result'].status}")
            elif duplicate.get("is_duplicate"):
                if st.button(
                    "Record duplicate and close", key="record_duplicate",
                    type="primary", disabled=bool(draft["posting_in_progress"]),
                    icon=":material/content_copy:",
                ):
                    _approve_invoice(draft, record_duplicate=True)
                    st.rerun()
            else:
                if not ready:
                    st.info("Resolve every line and clear validation or catalog errors before approval.")
                if st.button(
                    "Approve and post invoice", key="approve_invoice",
                    type="primary", disabled=not ready,
                    icon=":material/check_circle:",
                ):
                    _approve_invoice(draft)
                    st.rerun()
            if draft.get("workflow_result") is None and st.button(
                "Quarantine whole invoice", key="quarantine_invoice",
                disabled=bool(draft["posting_in_progress"]), icon=":material/archive:",
            ):
                _quarantine_draft(draft, "Reviewer chose to quarantine the complete invoice during review.")
                st.rerun()

        _render_timeline(draft)


with st.sidebar:
    st.header("Invoice workbench")
    st.caption("Review first, then post by approval")
    st.markdown(
        "1. Upload and read the invoice\n"
        "2. Review extracted values and catalog matches\n"
        "3. Resolve unmatched lines\n"
        "4. Approve before inventory is updated"
    )
    st.caption("A review draft is held in this browser session until it is posted or quarantined.")

workbench_tab, inventory_tab, history_tab = st.tabs(
    ["Workbench", "Inventory", "Invoice history"], on_change="rerun"
)

if workbench_tab.open:
    with workbench_tab:
        _render_workbench(st.session_state.get("invoice_draft"))

if inventory_tab.open:
    with inventory_tab:
        st.subheader("Inventory")
        st.caption("Showing up to 200 active products. Amounts are in JOD.")
        try:
            products = load_inventory()
            if products:
                st.dataframe(
                    products, hide_index=True, width="stretch", key="inventory_table",
                    alt="Current active inventory with stock, purchase cost, and selling price",
                )
            else:
                st.info("No active products are in inventory yet.")
        except InventoryViewError as error:
            st.error(str(error))

if history_tab.open:
    with history_tab:
        st.subheader("Invoice history")
        st.caption("Showing up to 200 recent invoices. Select a row for recorded lines and issues.")
        try:
            invoices = load_invoice_history()
            if invoices:
                selected = st.dataframe(
                    invoices, hide_index=True, width="stretch",
                    key="invoice_history_table", on_select="rerun",
                    selection_mode="single-row",
                    alt="Recent invoice outcomes, duplicate references, and quarantine issues",
                )
                if selected.selection.rows:
                    invoice_id = int(invoices[selected.selection.rows[0]]["ID"])
                    lines, issues = load_invoice_details(invoice_id)
                    st.markdown(f"#### Invoice {invoice_id}")
                    if lines:
                        st.dataframe(
                            lines, hide_index=True, width="stretch",
                            alt=f"Recorded inventory lines for invoice {invoice_id}",
                        )
                    if issues:
                        st.dataframe(
                            issues, hide_index=True, width="stretch",
                            alt=f"Recorded processing issues for invoice {invoice_id}",
                        )
            else:
                st.info("No invoice uploads have been recorded yet.")
        except InventoryViewError as error:
            st.error(str(error))
