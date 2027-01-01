"""Invoice review state and actions, independent of Streamlit rendering.

The selected source's ReviewDrafts remains lifecycle authority; this holds the active view,
bounded events and invoice-bound extraction client. It never resumes approval.
"""

from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
import re
from uuid import uuid4

from pydantic import StrictInt
from pydantic_ai import Tool

from invoice_app.access import AccessDenied, require_permission
from invoice_app.document_reader import DocumentReadError, InvoiceReading, read_invoice
from invoice_app.invoice_agent import AgentRun, InvoiceAgentError, OpenAIInvoiceAgent, build_invoice_agent
from invoice_app.invoice_models import (
    CatalogProduct, InvoiceApproval, InvoiceProposal, ProductMatch,
    normalize_identifier, validate_invoice_proposal,
)
from invoice_app.inventory_lookup import apply_product_choice
from invoice_app.inventory_views import InventoryViewError, load_invoice_details
from invoice_app.invoice_workflow import (
    InvoiceWorkflowError, WorkflowResult, process_extracted_invoice,
    quarantine_extracted_invoice, quarantine_failed_upload, restored_result,
)
from invoice_app.review_drafts import (
    DraftError, TERMINAL, create_draft, save_draft, restore_snapshot, reserve_ocr_retry,
)
from invoice_app.resource_limits import MAX_FILE_BYTES
from invoice_app.source_validation import validate_source_reading
from invoice_app.storage.base import InventoryStore, StorageError, get_store


INBOX_DIR = Path(__file__).resolve().parent.parent / "data" / "inbox"
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}


@dataclass
class ReviewState:
    draft_id: str
    draft_version: int
    signature: str
    file_key: str
    original_name: str
    stored_name: str
    stored_path: str
    reading: InvoiceReading | None = None
    agent_run: AgentRun | None = None
    extraction_agent: OpenAIInvoiceAgent | None = None
    read_error: str | None = None
    agent_error: str | None = None
    workflow_error: str | None = None
    persistence_error: str | None = None
    workflow_result: WorkflowResult | None = None
    posting_in_progress: bool = False
    events: list[dict] = field(default_factory=list)
    lookup_errors: list[str] = field(default_factory=list)
    match_results: dict[int, ProductMatch] = field(default_factory=dict)
    selected_products: dict[int, int] = field(default_factory=dict)
    selected_product_details: dict[int, CatalogProduct] = field(default_factory=dict)
    new_product_lines: list[int] = field(default_factory=list)
    catalog_search_results: dict[int, list[CatalogProduct]] = field(default_factory=dict)
    duplicate_result: dict | None = None
    posted_lines: list[dict] = field(default_factory=list)
    posted_details_error: str | None = None
    source: InventoryStore = field(default_factory=get_store, repr=False)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def review_source(draft: ReviewState) -> InventoryStore:
    """Keep a pending review pinned, even if environment settings are changed."""
    try:
        source = getattr(draft, "source", None)
        if source is None or source.identity != get_store().identity:
            raise DraftError("Inventory source changed. Restore the original source and reload the saved review.")
        return source
    except StorageError as error:
        raise DraftError(str(error)) from None


def add_event(draft: ReviewState, title: str, source: str, status: str, details: object,
               *, started_at: str | None = None, completed_at: str | None = None) -> None:
    now = utc_now()
    draft.events.append({
        "title": title, "source": source, "status": status, "details": details,
        "started_at": started_at or now, "completed_at": completed_at or now,
    })
    draft.events = draft.events[-100:]


def save_review(draft: ReviewState) -> bool:
    try:
        saved = save_draft(
            draft.draft_id, draft.draft_version, reading=draft.reading,
            agent_run=draft.agent_run, selected_products=draft.selected_products,
            new_product_lines=draft.new_product_lines,
            model_name=draft.extraction_agent.settings.model if draft.extraction_agent else None,
            settings=review_source(draft),
        )
        draft.draft_version, draft.persistence_error = saved.version, None
        return True
    except (DraftError, AccessDenied) as error:
        draft.persistence_error = str(error)
        return False


def resume_review(draft_id: str) -> ReviewState:
    source = get_store()
    saved = source.load_draft(draft_id)
    reading, run, selected, new_lines = restore_snapshot(saved.snapshot)
    draft = ReviewState(
        draft_id=saved.draft_id, draft_version=saved.version, signature=saved.source_hash,
        file_key=saved.draft_id, original_name=saved.original_name,
        stored_name=Path(saved.source_path).name, stored_path=saved.source_path,
        reading=reading, agent_run=run, selected_products=selected, new_product_lines=list(new_lines), source=source,
    )
    if saved.status in TERMINAL:
        draft.workflow_result = restored_result(saved, source)
    else:
        if not saved.snapshot.get("source_identity"):
            draft.persistence_error = "Save this legacy review to bind it to the selected inventory source before approval."
        if run is not None:
            catalog_checks(draft, run.proposal)
    add_event(draft, "Restored saved draft", "Inventory source", saved.status,
               {"draft_id": saved.draft_id, "version": saved.version})
    return draft


def record_agent_tool_events(draft: ReviewState, run: AgentRun | InvoiceAgentError) -> None:
    for call in run.tool_calls:
        add_event(
            draft,
            f"Agent tool · {call.name}",
            "Invoice agent tool result",
            "Cached failure" if call.cached and call.error else
            "Cached" if call.cached else "Failed" if call.error else "Completed",
            {"arguments": call.arguments, "result": call.result, "error": call.error, "cached": call.cached},
            started_at=call.started_at,
            completed_at=call.completed_at,
        )


def catalog_checks(draft: ReviewState, proposal: InvoiceProposal) -> None:
    try:
        result = review_source(draft).catalog(proposal)
    except DraftError as error:
        draft.lookup_errors = [str(error)]
        return
    for call in result.lookup_calls:
        add_event(
            draft, call["title"], "Cached inventory outcome" if call["cached"] else "Inventory source response",
            "Failed" if call["error"] else "Cached" if call["cached"] else "Completed",
            {"result": call["result"], "error": call["error"], "cached": call["cached"]},
            started_at=call["started_at"], completed_at=call["completed_at"],
        )
    draft.duplicate_result = result.duplicate_result
    draft.match_results = result.match_results
    draft.lookup_errors = result.lookup_errors


def extract_draft(draft: ReviewState) -> AgentRun:
    """Keep one invoice-bound agent, including its OCR outcomes, on review retry."""
    require_permission("review")
    source = review_source(draft)
    if draft.draft_id:
        saved = source.load_draft(draft.draft_id)
        if saved.status in TERMINAL or saved.version != draft.draft_version:
            raise InvoiceAgentError("The saved draft changed or completed. Reload the saved outcome before extraction.")
    if draft.extraction_agent is None:
        draft.extraction_agent = build_invoice_agent(draft.stored_path, draft.reading)
        tool = draft.extraction_agent.tools.get("read_invoice_text")
        if tool is not None and draft.draft_id:
            def read_page(page_number: StrictInt):
                # The framework validates typed arguments before reserving OCR.
                draft.draft_version = reserve_ocr_retry(
                    draft.draft_id, draft.draft_version, page_number,
                    settings=review_source(draft),
                )
                return tool.function(page_number=page_number)
            draft.extraction_agent.tools["read_invoice_text"] = Tool(
                read_page, name=tool.name, description=tool.description,
                takes_ctx=False, strict=True, sequential=True, max_retries=0,
            )
    try:
        return draft.extraction_agent.extract(draft.reading.text)
    except InvoiceAgentError as error:
        record_agent_tool_events(draft, error)
        add_event(draft, "Extraction call counts", "Invoice agent", "Failed", error.usage)
        raise


def quarantine_failed_draft(draft: ReviewState, issue: str) -> None:
    started = utc_now()
    try:
        result = quarantine_failed_upload(
            draft.stored_path, original_file_name=draft.original_name, issue=issue,
            draft_id=draft.draft_id, draft_version=draft.draft_version,
            settings=review_source(draft),
        )
        draft.workflow_result = result
        add_event(draft, "Quarantine unreadable invoice", "Quarantine workflow response",
                   result.status, {"invoice_id": result.invoice_id, "issues": list(result.issues)},
                   started_at=started, completed_at=utc_now())
    except (InvoiceWorkflowError, DraftError) as error:
        draft.workflow_error = str(error)
        add_event(draft, "Quarantine unreadable invoice", "Quarantine workflow response",
                   "Failed", str(error), started_at=started, completed_at=utc_now())


def reset_line_choices(draft: ReviewState, reason: str) -> None:
    previous_count = len(draft.selected_products) + len(draft.new_product_lines)
    draft.selected_products = {}
    draft.selected_product_details = {}
    draft.new_product_lines = []
    draft.catalog_search_results = {}
    if previous_count:
        add_event(
            draft, "Clear line choices after extraction change", "Review state",
            "Recorded", {"cleared_choices": previous_count, "reason": reason},
        )


def resolve_line(draft: ReviewState, number: int, product: CatalogProduct) -> None:
    require_permission("review")
    product_id = product.product_id
    draft.selected_products[number] = product_id
    draft.selected_product_details[number] = product
    draft.new_product_lines = [n for n in draft.new_product_lines if n != number]
    add_event(draft, f"Line {number}: catalog item selected", "Reviewer action", "Recorded",
               {"product_id": product_id, "internal_sku": product.internal_sku,
                "product_name": product.product_name})
    save_review(draft)


def draft_posting_ready(draft: ReviewState, run: AgentRun) -> bool:
    try:
        review_source(draft)
    except DraftError:
        return False
    if (draft.workflow_result is not None or draft.workflow_error or draft.persistence_error
            or run.validation_issues or draft.lookup_errors
            or draft.posting_in_progress or not Path(draft.stored_path).is_file()
            or (draft.duplicate_result or {}).get("is_duplicate")):
        return False
    return all(line_decision(draft, item.line_number).status in {"matched", "new"}
               for item in run.proposal.items)


def correct_review(draft: ReviewState, values: dict[str, str]) -> None:
    """Save reviewer corrections without changing source evidence or posting stock."""
    require_permission("review")
    source = review_source(draft)
    saved = source.load_draft(draft.draft_id)
    if saved.status in TERMINAL or saved.version != draft.draft_version:
        raise DraftError("The saved review changed or completed. Reload it before correcting fields.")
    if draft.agent_run is None or draft.reading is None or draft.workflow_error or draft.persistence_error:
        raise DraftError("Reload a saved extracted review before correcting fields.")
    proposal = draft.agent_run.proposal.model_copy(deep=True)
    fields = {name: getattr(proposal, name) for name in (
        "supplier_name", "invoice_number", "invoice_date", "subtotal", "tax", "total")}
    for item in proposal.items:
        for name in ("product_name", "supplier_sku", "barcode", "quantity", "unit_purchase_cost"):
            fields[f"{item.line_number}.{name}"] = getattr(item, name)
    if not values.keys() <= fields.keys() or any(not isinstance(v, str) or len(v) > 2000 for v in values.values()):
        raise DraftError("A review correction is unsupported or too long.")
    for key, value in values.items():
        if fields[key] is None:
            raise DraftError("An absent optional field cannot be added without source evidence.")
        fields[key].value = value if value.strip() else None
    issues = validate_invoice_proposal(proposal)
    issues.extend(validate_source_reading(proposal, draft.reading))
    draft.agent_run = replace(draft.agent_run, proposal=proposal, validation_issues=tuple(issues),
                              raw_proposal=draft.agent_run.raw_proposal or draft.agent_run.proposal)
    reset_line_choices(draft, "Reviewer corrections require fresh catalog checks.")
    draft.match_results, draft.duplicate_result, draft.lookup_errors = {}, None, []
    add_event(draft, "Invoice fields corrected", "Reviewer action", "Recorded", {"fields": sorted(values)})
    if save_review(draft):
        catalog_checks(draft, proposal)


def approve_invoice(draft: ReviewState, *, record_duplicate: bool = False, busy=nullcontext) -> None:
    require_permission("post")
    if draft.persistence_error or draft.workflow_error:
        return
    if draft.posting_in_progress or draft.workflow_result is not None:
        return
    run = draft.agent_run
    ready = draft_posting_ready(draft, run) if run is not None else False
    is_duplicate = (draft.duplicate_result or {}).get("is_duplicate")
    duplicate_ok = record_duplicate and is_duplicate and run is not None \
        and not run.validation_issues and not draft.lookup_errors
    if run is None or (not ready and not duplicate_ok):
        return
    started = utc_now()
    draft.posting_in_progress = True
    try:
        with busy("Posting the approved invoice atomically…"):
            result = process_extracted_invoice(
                draft.stored_path, original_file_name=draft.original_name,
                agent_run=run, approval=InvoiceApproval(
                    approved=True, selected_products=dict(draft.selected_products),
                    create_new_line_numbers=tuple(draft.new_product_lines),
                ),
                draft_id=draft.draft_id, draft_version=draft.draft_version,
                settings=review_source(draft),
            )
        draft.workflow_result, draft.workflow_error = result, None
        add_event(draft, "Approve and post invoice", "Invoice workflow response", result.status,
                   {
                       "invoice_id": result.invoice_id,
                       "duplicate_of_invoice_id": result.duplicate_of_invoice_id,
                       "line_count": result.line_count,
                       "created_internal_skus": list(result.created_internal_skus),
                       "issues": list(result.issues),
                   }, started_at=started, completed_at=utc_now())
        if result.invoice_id is not None:
            try:
                lines, issues = load_invoice_details(result.invoice_id, settings=review_source(draft))
                draft.posted_lines = lines
                add_event(draft, "Load committed invoice details", "Inventory source response",
                           "Completed", {"line_count": len(lines), "issue_count": len(issues)})
            except InventoryViewError as error:
                draft.posted_details_error = str(error)
                add_event(draft, "Load committed invoice details", "Inventory source response",
                           "Failed", str(error))
    except (InvoiceWorkflowError, DraftError) as error:
        draft.workflow_error = str(error)
        add_event(draft, "Approve and post invoice", "Invoice workflow response", "Unconfirmed",
                   str(error), started_at=started, completed_at=utc_now())
    finally:
        draft.posting_in_progress = False


def quarantine_draft(draft: ReviewState, reason: str) -> None:
    require_permission("review")
    if draft.persistence_error:
        return
    run = draft.agent_run
    if run is None:
        return
    started = utc_now()
    try:
        result = quarantine_extracted_invoice(
            draft.stored_path, original_file_name=draft.original_name,
            agent_run=run, issue=reason, draft_id=draft.draft_id, draft_version=draft.draft_version,
            settings=review_source(draft),
        )
        draft.workflow_result = result
        add_event(draft, "Quarantine whole invoice", "Quarantine workflow response",
                   result.status, {"invoice_id": result.invoice_id, "issues": list(result.issues)},
                   started_at=started, completed_at=utc_now())
    except (InvoiceWorkflowError, DraftError) as error:
        draft.workflow_error = str(error)
        add_event(draft, "Quarantine whole invoice", "Quarantine workflow response",
                   "Unconfirmed", str(error), started_at=started, completed_at=utc_now())


def start_invoice_review(original_name: str, content: bytes, signature: str) -> ReviewState:
    """Stage and register an upload before reading or making a paid request."""
    require_permission("review")
    source = get_store()
    if len(content) > MAX_FILE_BYTES:
        raise DraftError("This file is larger than 25 MB. Choose a smaller invoice file.")
    name = Path(original_name.replace("\\", "/")).name
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "invoice"
    if Path(safe_name).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise DraftError("This file type is not supported.")
    safe_name = Path(safe_name).stem[:80] + Path(safe_name).suffix.lower()
    stored_name = f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid4().hex}_{safe_name}"
    stored_path = INBOX_DIR / stored_name
    try:
        INBOX_DIR.mkdir(parents=True, exist_ok=True)
        with stored_path.open("xb") as saved_file:
            saved_file.write(content)
    except OSError:
        raise DraftError("The upload could not be saved. Check inbox permissions and disk space.") from None
    try:
        saved = create_draft(stored_path, name, settings=source)
    except DraftError as error:
        raise DraftError(f"{error}\nThe upload is preserved in the inbox. Use inbox recovery after storage is available.") from None
    draft = ReviewState(saved.draft_id, saved.version, signature, uuid4().hex[:10],
                        original_name, stored_name, str(stored_path), source=source)
    add_event(draft, "Invoice file saved", "Upload request", "Completed",
              {"file_name": name, "size_bytes": len(content), "stored_name": stored_name})
    return draft


def read_and_extract(draft: ReviewState, *, retry: bool = False, busy=nullcontext) -> None:
    """Initial and failed-upload retries share one save-before-extract sequence.

    The optional context factory lets the UI show its existing spinners; offline
    callers need no renderer. Decisions and errors belong to this service.
    """
    require_permission("review")
    started = utc_now()
    title = "Retry invoice reading" if retry else "Read invoice text"
    try:
        review_source(draft)
        with busy("Retrying invoice reading…" if retry else "Reading invoice pages…"):
            reading = read_invoice(Path(draft.stored_path))
        draft.reading = reading
        if not save_review(draft):
            return
        add_event(draft, title, "Document reader response", "Completed",
                  {"methods": list(reading.methods_used), "pages": len(reading.pages),
                   "unreadable_pages": list(reading.unreadable_pages)},
                  started_at=started, completed_at=utc_now())
    except DraftError as error:
        draft.workflow_error = str(error)
        return
    except DocumentReadError as error:
        draft.read_error = str(error)
        add_event(draft, title, "Document reader response", "Failed", str(error),
                  started_at=started, completed_at=utc_now())
        quarantine_failed_draft(draft, f"Document reading failed: {error}")
        return
    _extract_and_save(draft, retry=retry, quarantine_on_error=True, busy=busy)


def _extract_and_save(draft: ReviewState, *, retry: bool, quarantine_on_error: bool, busy) -> None:
    started = utc_now()
    title = "Retry invoice extraction" if retry else "Extract invoice fields"
    try:
        with busy("Retrying invoice extraction…" if retry else "Extracting invoice fields…"):
            run = extract_draft(draft)
        if retry:
            reason = ("A retried extraction replaced the previous proposal." if quarantine_on_error else
                      "A new extraction proposal replaced the previous line set.")
            reset_line_choices(draft, reason)
        draft.agent_run, draft.agent_error, draft.lookup_errors = run, None, []
        if not save_review(draft):
            return
        add_event(draft, title, "OpenAI Responses API response", "Completed",
                  {"response_id": run.response_id, "tool_calls": len(run.tool_calls), "usage": run.usage,
                   "validation_issues": list(run.validation_issues)},
                  started_at=started, completed_at=utc_now())
        record_agent_tool_events(draft, run)
        catalog_checks(draft, run.proposal)
    except (InvoiceAgentError, DraftError) as error:
        draft.agent_error = str(error)
        add_event(draft, title, "OpenAI Responses API response", "Failed", str(error),
                  started_at=started, completed_at=utc_now())
        if quarantine_on_error:
            quarantine_failed_draft(draft, f"AI extraction failed: {error}")


def retry_extraction(draft: ReviewState, *, busy=nullcontext) -> None:
    require_permission("review")
    if draft.persistence_error:
        return
    if draft.reading is None or not Path(draft.stored_path).is_file():
        draft.agent_error = "The invoice file is no longer available in the inbox. Upload it again to retry."
        return
    _extract_and_save(draft, retry=True, quarantine_on_error=False, busy=busy)


def retry_failed_upload(draft: ReviewState, *, busy=nullcontext) -> ReviewState:
    require_permission("review")
    if draft.persistence_error:
        return draft
    saved = review_source(draft).load_draft(draft.draft_id)
    if saved.status in TERMINAL or saved.version != draft.draft_version or draft.agent_run is not None:
        # SQL/file failure must never turn a saved proposal into another paid request.
        return resume_review(draft.draft_id)
    if not Path(draft.stored_path).is_file():
        draft.read_error = "The invoice file is no longer available in the inbox. Upload it again to retry."
        return draft
    draft.workflow_error = draft.read_error = draft.agent_error = None
    read_and_extract(draft, retry=True, busy=busy)
    return draft


def upload_action(draft: ReviewState | None, signature: str) -> str:
    if draft is None:
        return "new"
    if draft.signature == signature and draft.workflow_result is None:
        return "retry" if draft.workflow_error else "open"
    if draft.workflow_result is None and Path(draft.stored_path).is_file():
        return "blocked"
    return "new"


def line_match(draft: ReviewState, number: int) -> ProductMatch:
    return draft.match_results.get(number, ProductMatch(
        "lookup_error", lookup_errors=("Catalog checks are not available.",)))


def line_decision(draft: ReviewState, number: int) -> ProductMatch:
    return apply_product_choice(line_match(draft, number), draft.selected_products.get(number),
                                number in draft.new_product_lines)


def catalog_needs_retry(draft: ReviewState) -> bool:
    return bool(draft.lookup_errors) or any(match.status in {"conflict", "lookup_error"}
                                            for match in draft.match_results.values())


def review_counts(draft: ReviewState, run: AgentRun) -> tuple[int, int, int]:
    matched = sum(line_match(draft, item.line_number).status == "matched" for item in run.proposal.items)
    resolved = len(draft.selected_products) + len(draft.new_product_lines)
    needs_mapping = sum(line_match(draft, item.line_number).status != "matched"
                        and item.line_number not in draft.selected_products
                        and item.line_number not in draft.new_product_lines for item in run.proposal.items)
    return matched, resolved, needs_mapping


def compatible_products(products: list[CatalogProduct], barcode: str | None) -> list[CatalogProduct]:
    code = normalize_identifier(barcode) if barcode and barcode.strip() else ""
    return [product for product in products if not code or not product.barcode or normalize_identifier(product.barcode) == code]


def search_line_catalog(draft: ReviewState, number: int, query: str) -> None:
    started = utc_now()
    try:
        results = review_source(draft).search(query)
        draft.catalog_search_results[number] = results
        # Activity keeps the same display rows; application logic uses typed products.
        rows = [{"Product ID": p.product_id, "Internal SKU": p.internal_sku, "Product": p.product_name,
                 "Barcode": p.barcode or "—", "On hand": p.quantity_on_hand or "—",
                 "Purchase cost (JOD)": p.purchase_cost or "—"} for p in results]
        add_event(draft, f"Line {number}: search catalog", "Inventory source response", "Completed",
                  {"query": query, "result_count": len(results), "results": rows},
                  started_at=started, completed_at=utc_now())
    except (InventoryViewError, DraftError) as error:
        draft.catalog_search_results[number] = []
        add_event(draft, f"Line {number}: search catalog", "Inventory source response", "Failed", str(error),
                  started_at=started, completed_at=utc_now())
        raise InventoryViewError(str(error)) from None


def request_new_product(draft: ReviewState, number: int, description: str) -> None:
    require_permission("review")
    if number not in draft.new_product_lines:
        draft.new_product_lines.append(number)
    add_event(draft, f"Line {number}: new product requested", "Reviewer action", "Recorded",
              {"invoice_description": description})
    save_review(draft)


def clear_line_choice(draft: ReviewState, number: int) -> None:
    require_permission("review")
    draft.selected_products.pop(number, None)
    draft.selected_product_details.pop(number, None)
    draft.new_product_lines = [n for n in draft.new_product_lines if n != number]
    add_event(draft, f"Line {number}: reviewer choice cleared", "Reviewer action", "Recorded", {})
    save_review(draft)

