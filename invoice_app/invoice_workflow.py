"""Controlled flow from an approved invoice draft to posting or quarantine."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from uuid import uuid4

from invoice_app.database import DatabaseSettings
from invoice_app.agent_run_history import AgentRunHistoryError, record_agent_run
from invoice_app.invoice_agent import AgentRun
from invoice_app.invoice_models import InvoiceApproval, InvoiceProposal, validate_invoice_approval
from invoice_app.invoice_posting import (
    PostingResult,
    post_invoice,
)
from invoice_app.invoice_quarantine import (
    InvoiceQuarantineError,
    QuarantineResult,
    quarantine_invoice,
)


class InvoiceWorkflowError(RuntimeError):
    """A workflow failure that needs attention outside normal posting."""

    def __init__(self, message: str, *, result: "WorkflowResult | None" = None) -> None:
        super().__init__(message)
        self.result = result


@dataclass(frozen=True)
class WorkflowResult:
    """The terminal result returned by an approved workflow action."""

    status: str
    invoice_id: int | None
    stored_file_path: str | None
    message: str
    issues: tuple[str, ...]
    duplicate_of_invoice_id: int | None = None
    line_count: int = 0
    created_internal_skus: tuple[str, ...] = ()


def process_extracted_invoice(
    source_path: str | Path,
    *,
    original_file_name: str,
    agent_run: AgentRun,
    settings: DatabaseSettings | None = None,
    record_run: bool = True,
    approval: InvoiceApproval | None = None,
) -> WorkflowResult:
    """Post an approved, valid extraction or quarantine the complete invoice."""

    approval_issues = validate_invoice_approval(agent_run.proposal, approval)
    if approval_issues:
        # An unapproved draft stays in the inbox, without even a quarantine write.
        raise InvoiceWorkflowError("; ".join(approval_issues))
    source_file = _safe_inbox_file(source_path)
    issues = tuple(str(issue) for issue in agent_run.validation_issues)
    if issues:
        result = _quarantine(
            source_file,
            original_file_name=original_file_name,
            issues=issues,
            proposal=agent_run.proposal,
            settings=settings,
        )
        return record_terminal_run(result, agent_run, settings) if record_run else result

    processed_file = _move_to_processed(source_file)
    try:
        posting = post_invoice(
            agent_run.proposal,
            original_file_name=original_file_name,
            stored_file_path=str(processed_file),
            settings=settings,
            approval=approval,
        )
    except Exception as error:
        _restore_to_inbox(processed_file, source_file)
        result = _quarantine(
            source_file,
            original_file_name=original_file_name,
            issues=(str(error),),
            proposal=agent_run.proposal,
            settings=settings,
        )
        return record_terminal_run(result, agent_run, settings) if record_run else result

    result = _posting_result(posting, processed_file)
    return record_terminal_run(result, agent_run, settings) if record_run else result


def quarantine_failed_upload(
    source_path: str | Path,
    *,
    original_file_name: str,
    issue: str,
    settings: DatabaseSettings | None = None,
) -> WorkflowResult:
    """Quarantine a file when reading or AI extraction fails before a proposal."""

    result = _quarantine(
        _safe_inbox_file(source_path),
        original_file_name=original_file_name,
        issues=(issue,),
        settings=settings,
    )
    return record_terminal_run(result, None, settings)


def quarantine_extracted_invoice(
    source_path: str | Path,
    *,
    original_file_name: str,
    agent_run: AgentRun,
    issue: str,
    settings: DatabaseSettings | None = None,
) -> WorkflowResult:
    """Quarantine a reviewed draft without making inventory changes."""

    result = _quarantine(
        _safe_inbox_file(source_path),
        original_file_name=original_file_name,
        issues=(issue,),
        proposal=agent_run.proposal,
        settings=settings,
    )
    return record_terminal_run(result, agent_run, settings)


def record_terminal_run(
    result: WorkflowResult,
    agent_run: AgentRun | None,
    settings: DatabaseSettings | None,
) -> WorkflowResult:
    try:
        record_agent_run(
            agent_run,
            invoice_id=result.invoice_id,
            final_status=result.status,
            error_text="; ".join(result.issues) if result.issues else None,
            settings=settings,
        )
    except AgentRunHistoryError as error:
        raise InvoiceWorkflowError(
            f"{result.status} completed for invoice {result.invoice_id}, but run history could not be recorded.",
            result=result,
        ) from error
    return result


def _quarantine(
    source_file: Path,
    *,
    original_file_name: str,
    issues: Sequence[str],
    proposal: InvoiceProposal | None = None,
    settings: DatabaseSettings | None,
) -> WorkflowResult:
    try:
        result = quarantine_invoice(
            source_file,
            original_file_name=original_file_name,
            issues=issues,
            proposal=proposal,
            settings=settings,
        )
    except InvoiceQuarantineError as error:
        raise InvoiceWorkflowError(str(error)) from error
    return _quarantine_result(result, issues)


def _posting_result(result: PostingResult, stored_file: Path) -> WorkflowResult:
    if result.status == "Duplicate":
        message = (
            "Duplicate invoice skipped; no inventory changes were made. "
            f"It was recorded as invoice {result.invoice_id}."
        )
    else:
        message = (
            f"Invoice posted successfully with {result.line_count} line(s). "
            f"Database invoice ID: {result.invoice_id}."
        )
    return WorkflowResult(
        status=result.status,
        invoice_id=result.invoice_id,
        stored_file_path=str(stored_file),
        message=message,
        issues=(),
        duplicate_of_invoice_id=result.duplicate_of_invoice_id,
        line_count=result.line_count,
        created_internal_skus=result.created_internal_skus,
    )


def _quarantine_result(
    result: QuarantineResult,
    issues: Sequence[str],
) -> WorkflowResult:
    return WorkflowResult(
        status="Quarantined",
        invoice_id=result.invoice_id,
        stored_file_path=result.stored_file_path,
        message=(
            "Invoice quarantined; no inventory changes were made. "
            f"Recorded {result.issue_count} issue(s)."
        ),
        issues=tuple(issues),
    )


def _safe_inbox_file(source_path: str | Path) -> Path:
    inbox_root = (Path(__file__).resolve().parent.parent / "data" / "inbox").resolve()
    source_file = Path(source_path).resolve()
    if source_file.parent != inbox_root or not source_file.is_file():
        raise InvoiceWorkflowError("The invoice must be an existing file directly inside data/inbox.")
    return source_file


def _move_to_processed(source_file: Path) -> Path:
    processed_root = (Path(__file__).resolve().parent.parent / "data" / "processed").resolve()
    processed_root.mkdir(parents=True, exist_ok=True)
    target_file = processed_root / f"{source_file.stem}_processed_{uuid4().hex[:8]}{source_file.suffix}"
    try:
        source_file.replace(target_file)
    except OSError as error:
        raise InvoiceWorkflowError("The invoice could not be moved to data/processed.") from error
    return target_file


def _restore_to_inbox(processed_file: Path, source_file: Path) -> None:
    try:
        processed_file.replace(source_file)
    except OSError as error:
        raise InvoiceWorkflowError(
            "Posting failed and the invoice could not be restored to data/inbox."
        ) from error
