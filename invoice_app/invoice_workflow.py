"""Approved actions with SQL-authoritative outcomes and retryable file/history work."""

from dataclasses import dataclass
from pathlib import Path

from invoice_app.access import require_permission
from invoice_app.database import DatabaseSettings
from invoice_app.invoice_agent import AgentRun
from invoice_app.invoice_models import InvoiceApproval, validate_invoice_approval
from invoice_app.invoice_posting import InvoicePostingError, post_invoice
from invoice_app.invoice_quarantine import InvoiceQuarantineError, quarantine_invoice
from invoice_app.review_drafts import (
    DraftError, TERMINAL, create_draft, save_draft, load_draft, reconcile_draft,
)


class InvoiceWorkflowError(RuntimeError):
    """The SQL draft needs reloading before another action is attempted."""


@dataclass(frozen=True)
class WorkflowResult:
    status: str
    invoice_id: int | None
    stored_file_path: str | None
    message: str
    issues: tuple[str, ...]
    duplicate_of_invoice_id: int | None = None
    line_count: int = 0
    created_internal_skus: tuple[str, ...] = ()
    reconciliation_warnings: tuple[str, ...] = ()


def restored_result(draft, settings=None):
    warnings = reconcile_draft(draft.draft_id, settings)
    saved = draft.snapshot.get("terminal_result", {})
    messages = {
        "Processed": "Invoice posted successfully.",
        "Duplicate": "Duplicate invoice skipped; no inventory changes were made.",
        "Quarantined": "Invoice quarantined; no inventory changes were made.",
    }
    return WorkflowResult(
        status=draft.status, invoice_id=draft.invoice_id, stored_file_path=draft.target_path,
        message=messages[draft.status] + f" Database invoice ID: {draft.invoice_id}.",
        issues=tuple(draft.snapshot.get("terminal_issues", [])),
        duplicate_of_invoice_id=saved.get("duplicate_of_invoice_id"),
        line_count=saved.get("line_count", 0),
        created_internal_skus=tuple(saved.get("created_internal_skus", [])),
        reconciliation_warnings=warnings,
    )


def _prepare(source_path, original_file_name, run, approval, settings, draft_id):
    if draft_id is not None:
        return load_draft(draft_id, settings)
    draft = create_draft(source_path, original_file_name, agent_run=run, settings=settings)
    if draft.status in TERMINAL or run is None:
        return draft
    return save_draft(draft.draft_id, draft.version, reading=None, agent_run=run,
                      selected_products=approval.selected_products if approval else {},
                      new_product_lines=approval.create_new_line_numbers if approval else (), settings=settings)


def process_extracted_invoice(
    source_path: str | Path, *, original_file_name: str, agent_run: AgentRun,
    settings: DatabaseSettings | None = None, approval: InvoiceApproval | None = None,
    draft_id: str | None = None, draft_version: int | None = None,
) -> WorkflowResult:
    require_permission("post")
    require_permission("review")
    issues = validate_invoice_approval(agent_run.proposal, approval)
    if issues:
        raise InvoiceWorkflowError("; ".join(issues))
    try:
        draft = _prepare(source_path, original_file_name, agent_run, approval, settings, draft_id)
        if draft.status in TERMINAL:
            return restored_result(draft, settings)
        version = draft.version if draft_version is None else draft_version
        if agent_run.validation_issues:
            quarantine_invoice(draft.source_path, original_file_name=draft.original_name,
                               issues=agent_run.validation_issues, proposal=agent_run.proposal,
                               settings=settings, draft_id=draft.draft_id, draft_version=version)
        else:
            post_invoice(agent_run.proposal, original_file_name=draft.original_name,
                         stored_file_path=draft.source_path, settings=settings, approval=approval,
                         draft_id=draft.draft_id, draft_version=version)
        return restored_result(load_draft(draft.draft_id, settings), settings)
    except (InvoicePostingError, InvoiceQuarantineError, DraftError) as error:
        # A lost commit acknowledgement is not proof of rollback. Never move or
        # quarantine a file based on that exception. SQL decides on reload.
        raise InvoiceWorkflowError(str(error)) from None


def quarantine_failed_upload(source_path, *, original_file_name, issue, settings=None,
                             draft_id=None, draft_version=None):
    return _quarantine_action(source_path, original_file_name, None, issue, settings, draft_id, draft_version)


def quarantine_extracted_invoice(source_path, *, original_file_name, agent_run, issue,
                                 settings=None, draft_id=None, draft_version=None):
    return _quarantine_action(source_path, original_file_name, agent_run, issue, settings, draft_id, draft_version)


def _quarantine_action(source_path, original_name, run, issue, settings, draft_id, version):
    require_permission("review")
    try:
        draft = _prepare(source_path, original_name, run, None, settings, draft_id)
        if draft.status not in TERMINAL:
            quarantine_invoice(draft.source_path, original_file_name=draft.original_name,
                               issues=(issue,), proposal=run.proposal if run else None, settings=settings,
                               draft_id=draft.draft_id, draft_version=draft.version if version is None else version)
        return restored_result(load_draft(draft.draft_id, settings), settings)
    except (InvoiceQuarantineError, DraftError) as error:
        raise InvoiceWorkflowError(str(error)) from None
