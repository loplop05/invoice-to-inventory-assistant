"""Streamlit composition root and review presentation."""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
import re

import streamlit as st

from invoice_app.access import AccessDenied, require_permission
from invoice_app.document_reader import InvoiceReading
from invoice_app.invoice_agent import AgentRun
from invoice_app.invoice_models import EvidenceField, InvoiceLineProposal, InvoiceProposal, CatalogProduct, ProductMatch
from invoice_app.invoice_workflow import WorkflowResult
from invoice_app.invoice_review import (
    ReviewState, start_invoice_review, read_and_extract, retry_extraction, retry_failed_upload,
    save_review, resume_review, catalog_checks, resolve_line,
    draft_posting_ready, approve_invoice, quarantine_draft,
    request_new_product, clear_line_choice, search_line_catalog, compatible_products,
    line_match, catalog_needs_retry, review_counts, upload_action,
)
from invoice_app.review_drafts import (
    DraftError, create_draft, list_drafts, reconcile_draft, unregistered_inbox_files,
)
from invoice_app.resource_limits import MAX_FILE_BYTES
from invoice_app.inventory_views import InventoryViewError, load_inventory, load_invoice_details, load_invoice_history


st.set_page_config(
    page_title="Invoice Agent Workbench",
    page_icon=":material/receipt_long:",
    layout="wide",
)

try:
    require_permission("read")
except AccessDenied as error:
    st.error(str(error))
    st.stop()


def _open_review(draft_id: str) -> None:
    st.session_state["invoice_draft"] = resume_review(draft_id)


def _render_saved_reviews() -> None:
    with st.expander("Saved reviews and recovery"):
        try:
            unsaved = bool(st.session_state.get("invoice_draft") and st.session_state["invoice_draft"].persistence_error)
            pending = list_drafts()
            if pending:
                by_id = {draft.draft_id: draft for draft in pending}
                chosen = st.selectbox("Saved review", list(by_id),
                                      format_func=lambda key: f"{by_id[key].original_name} · {by_id[key].status} · {key[:8]}")
                if st.button("Open saved review", disabled=unsaved):
                    _open_review(chosen)
                    st.rerun()
            else:
                st.caption("No pending reviews are saved.")
            recovering = list_drafts(recovery=True)
            st.caption(f"{len(recovering)} terminal draft(s) need file or history recovery (up to 100 shown).")
            if recovering and st.button("Retry file and history recovery"):
                require_permission("review")
                for saved in recovering:
                    warnings = reconcile_draft(saved.draft_id)
                    for warning in warnings:
                        st.warning(f"{saved.original_name}: {warning}")
                st.success("Recovery pass finished. SQL inventory actions were not repeated.")
            if st.button("Find unregistered inbox uploads"):
                st.session_state["orphan_uploads"] = [str(path) for path in unregistered_inbox_files()]
            orphans = st.session_state.get("orphan_uploads", [])
            if orphans:
                orphan = st.selectbox("Preserved inbox file", orphans, format_func=lambda path: Path(path).name)
                if st.button("Register preserved upload for review", disabled=unsaved):
                    saved = create_draft(orphan, Path(orphan).name)
                    _open_review(saved.draft_id)
                    st.session_state.pop("orphan_uploads", None)
                    st.rerun()
        except (DraftError, AccessDenied) as error:
            st.warning(str(error))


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


def _catalog_label(product: CatalogProduct) -> str:
    return f"{product.product_name} · {product.internal_sku}"


def _selected_product(draft: ReviewState, number: int) -> CatalogProduct | None:
    selected = draft.selected_product_details.get(number)
    if selected is None and number in draft.selected_products:
        return CatalogProduct(draft.selected_products[number], "Rechecked on approval",
                              f"Saved product ID {draft.selected_products[number]}")
    return selected


def _render_line_mapping(draft: ReviewState, item: InvoiceLineProposal, match: ProductMatch) -> None:
    number = item.line_number
    key = f"{draft.file_key}_{number}"
    manual = _selected_product(draft, number)
    create_new = number in draft.new_product_lines

    if manual:
        st.badge("Reviewer selected", color="blue", icon=":material/person_check:")
        st.write(_catalog_label(manual))
    elif create_new:
        st.badge("New product on approval", color="orange", icon=":material/add_box:")
        st.write(f"New catalog name from invoice: **{_field_text(item.product_name)}**")
    elif match.status == "matched":
        st.badge(f"Matched by {match.match_type}", color="green", icon=":material/check_circle:")
        st.write(_catalog_label(match.product))
    elif match.status == "ambiguous":
        st.badge("Needs mapping · multiple exact names", color="orange", icon=":material/warning:")
    elif match.status == "conflict":
        st.badge("Conflicting identifiers", color="red", icon=":material/error:")
    elif match.status == "lookup_error":
        st.badge("Catalog lookup failed", color="red", icon=":material/error:")
    else:
        st.badge("Needs mapping", color="orange", icon=":material/pending:")

    st.markdown("**Match evidence**")
    st.write({
        "Invoice description": _field_text(item.product_name),
        "Supplier SKU": _field_text(item.supplier_sku),
        "Barcode": _field_text(item.barcode),
        "Catalog matching fields": list(match.matching_fields) or "No exact code or name match",
    })
    if match.product:
        st.caption(
            f"Catalog lookup matched on {match.match_type}; "
            f"Product ID {match.product.product_id}."
        )
    elif match.candidates:
        st.dataframe(
            [{
                "Product ID": product.product_id,
                "Product": product.product_name,
                "Internal SKU": product.internal_sku,
                "Barcode": product.barcode or "—",
            } for product in match.candidates],
            hide_index=True, width="stretch",
            alt=f"Catalog candidates returned for invoice line {number}",
        )
    for error in match.lookup_errors:
        st.error(error)

    may_change_name_match = (
        match.status == "matched" and match.match_type == "exact product name"
    )
    if match.status in {"unmatched", "ambiguous"} or may_change_name_match:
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
                    try:
                        with st.spinner("Searching the SQL catalog…"):
                            search_line_catalog(draft, number, query)
                    except InventoryViewError as error:
                        st.error(str(error))
            results = compatible_products(draft.catalog_search_results.get(number, []), item.barcode.value)
            if results:
                by_id = {row.product_id: row for row in results}
                selected_id = st.selectbox(
                    f"Catalog result for line {number}",
                    options=list(by_id),
                    index=None,
                    format_func=lambda pid: _catalog_label(by_id[pid]),
                    key=f"catalog_choice_{key}",
                )
                if st.button("Use selected catalog item", key=f"use_catalog_{key}",
                             disabled=selected_id is None):
                    resolve_line(draft, number, by_id[selected_id])
                    st.rerun()
            elif number in draft.catalog_search_results:
                st.caption("No active search result has a compatible barcode for this invoice line.")

    if match.status == "conflict":
        st.error(
            "The supplier SKU and barcode resolve to different catalog products. "
            "This review screen cannot edit catalog identifiers. Correct the catalog "
            "record, then retry the catalog checks."
        )

    if match.status == "unmatched" and not manual and not create_new:
        st.caption("No exact code or name match was returned. Map an existing item or create one from this description.")
        if st.button("Create new product on approval", key=f"create_new_{key}",
                     icon=":material/add:"):
            request_new_product(draft, number, _field_text(item.product_name))
            st.rerun()
    if manual or create_new:
        if st.button("Clear reviewer choice", key=f"clear_choice_{key}"):
            clear_line_choice(draft, number)
            st.rerun()


def _render_line_review(draft: ReviewState, run: AgentRun) -> None:
    proposal, issues = run.proposal, run.validation_issues
    rows = []
    for item in proposal.items:
        match = line_match(draft, item.line_number)
        selected = _selected_product(draft, item.line_number)
        new_product = item.line_number in draft.new_product_lines
        if selected:
            suggested, status = f"{_catalog_label(selected)} (reviewer selection)", "Reviewer selected"
        elif new_product:
            suggested, status = f"New product from: {_field_text(item.product_name)}", "New product on approval"
        elif match.product:
            suggested, status = _catalog_label(match.product), f"Matched by {match.match_type}"
        elif match.status == "conflict":
            suggested, status = "Conflicting catalog products", "Identifier conflict"
        elif match.status == "ambiguous":
            suggested, status = "Multiple exact-name results", "Needs mapping"
        elif match.status == "lookup_error":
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
        match = line_match(draft, item.line_number)
        line_issues = _line_validation_issues(issues, item.line_number)
        needs_attention = (
            match.status != "matched"
            and item.line_number not in draft.selected_products
            and item.line_number not in draft.new_product_lines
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


def _render_timeline(draft: ReviewState) -> None:
    events = list(draft.events)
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


def _render_posting_result(draft: ReviewState) -> None:
    result: WorkflowResult | None = draft.workflow_result
    if result:
        for warning in result.reconciliation_warnings:
            st.warning(warning)
    if result is None:
        if draft.workflow_error:
            st.error(f"The backend did not return a confirmed workflow result: {draft.workflow_error}")
        return
    if result.status == "Processed":
        st.success(f"Invoice posted successfully · invoice ID {result.invoice_id} · {result.line_count} line(s).")
        if result.created_internal_skus:
            st.write("New catalog items created: " + ", ".join(result.created_internal_skus))
        if draft.posted_lines:
            st.dataframe(
                draft.posted_lines, hide_index=True, width="stretch",
                alt="Invoice lines committed to inventory with quantities and catalog identifiers",
            )
        elif draft.posted_details_error:
            st.warning(f"Posting succeeded, but committed line details could not be loaded: {draft.posted_details_error}")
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


def _render_workbench(draft: ReviewState | None) -> None:
    st.title("Invoice Agent Workbench", icon=":material/receipt_long:")
    st.caption("Review extracted evidence and catalog decisions before inventory changes are approved.")
    _render_saved_reviews()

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
            action = upload_action(draft, signature)
            if len(content) > MAX_FILE_BYTES:
                st.error("This file is larger than 25 MB. Choose a smaller invoice file.")
            elif action == "blocked":
                st.warning("Finish or quarantine the invoice already open before starting another.")
            elif action == "open":
                st.caption("This file is already loaded below; use its review actions instead of extracting it again.")
            elif action == "retry":
                if st.button("Retry reading and extraction", key="retry_failed_upload",
                             icon=":material/refresh:"):
                    st.session_state.update(invoice_draft=retry_failed_upload(draft, busy=st.spinner))
                    st.rerun()
            elif st.button(
                "Read and extract invoice", type="primary",
                icon=":material/upload_file:", key="read_extract_invoice",
            ):
                try:
                    current = start_invoice_review(uploaded.name, content, signature)
                    st.session_state["invoice_draft"] = current
                    read_and_extract(current, busy=st.spinner)
                except DraftError as error:
                    st.error(str(error))
                else:
                    st.rerun()
        else:
            st.caption("Upload a PDF or image to begin a review draft.")

    if draft is None:
        st.info("No invoice is open. Upload one above to see its details, extracted text, and review workspace.")
        return

    with st.container(border=True):
        st.caption(f"Reviewing **{draft.original_name}** · {draft.stored_name}")
        if draft.persistence_error:
            st.error(f"Review changes are not saved: {draft.persistence_error}")
            if st.button("Retry saving review without extraction"):
                if save_review(draft):
                    if draft.agent_run:
                        catalog_checks(draft, draft.agent_run.proposal)
                st.rerun()
            st.caption("Reloading uses the last SQL snapshot and discards unsaved changes in this view.")
            if st.button("Reload last saved review"):
                _open_review(draft.draft_id)
                st.rerun()
        if draft.workflow_error and st.button("Reload saved SQL outcome"):
            _open_review(draft.draft_id)
            st.rerun()
        _render_posting_result(draft)
        if draft.read_error:
            st.error(f"Invoice text could not be read: {draft.read_error}")
        if draft.agent_error:
            st.error(f"Invoice extraction did not complete: {draft.agent_error}")

        run: AgentRun | None = draft.agent_run
        reading: InvoiceReading | None = draft.reading
        if run is None:
            if draft.workflow_result is None and not draft.persistence_error:
                if st.button("Read and extract saved upload", key="extract_saved_upload"):
                    st.session_state.update(invoice_draft=retry_failed_upload(draft, busy=st.spinner))
                    st.rerun()
            if draft.workflow_error:
                st.caption("The file remains in the inbox because quarantine did not complete.")
                if uploaded is None and st.button(
                    "Retry reading and extraction",
                    key="retry_failed_upload_in_review",
                    icon=":material/refresh:",
                ):
                    st.session_state.update(invoice_draft=retry_failed_upload(draft, busy=st.spinner))
                    st.rerun()
            _render_source_text(reading)
            _render_timeline(draft)
            return

        if draft.workflow_result is not None:
            _render_source_text(reading)
            _render_timeline(draft)
            return

        proposal = run.proposal
        columns = st.columns(4)
        columns[0].metric("Supplier", _field_text(proposal.supplier_name))
        columns[1].metric("Invoice", _field_text(proposal.invoice_number))
        columns[2].metric("Lines", len(proposal.items))
        columns[3].metric("Field validation", "Passed" if not run.validation_issues else "Needs attention")

        duplicate = draft.duplicate_result or {}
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
                retry_extraction(draft, busy=st.spinner)
                st.rerun()
        catalog_checks_need_retry = catalog_needs_retry(draft)
        if draft.lookup_errors:
            for error in dict.fromkeys(draft.lookup_errors):
                st.error(error)
        if catalog_checks_need_retry:
            if st.button("Retry catalog checks", key="retry_catalog_checks", icon=":material/refresh:"):
                catalog_checks(draft, run.proposal)
                st.rerun()

        if draft.workflow_error:
            st.error(f"Workflow response: {draft.workflow_error}")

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
            matched, resolved, needs_mapping = review_counts(draft, run)
            st.caption(f"SQL matched: {matched} · reviewer resolved: {resolved} · needs mapping: {needs_mapping}")
            _render_line_review(draft, run)

            ready = draft_posting_ready(draft, run)
            if duplicate.get("is_duplicate"):
                if st.button(
                    "Record duplicate and close", key="record_duplicate",
                    type="primary", disabled=bool(draft.posting_in_progress),
                    icon=":material/content_copy:",
                ):
                    approve_invoice(draft, record_duplicate=True, busy=st.spinner)
                    st.rerun()
            else:
                if not ready:
                    st.info("Resolve every line and clear validation or catalog errors before approval.")
                if st.button(
                    "Approve and post invoice", key="approve_invoice",
                    type="primary", disabled=not ready,
                    icon=":material/check_circle:",
                ):
                    approve_invoice(draft, busy=st.spinner)
                    st.rerun()
            if draft.workflow_result is None and st.button(
                "Quarantine whole invoice", key="quarantine_invoice",
                disabled=bool(draft.posting_in_progress), icon=":material/archive:",
            ):
                quarantine_draft(draft, "Reviewer chose to quarantine the complete invoice during review.")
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
    st.caption("Reviews and mapping choices are saved in SQL Server. Use Saved reviews after a restart.")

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
