"""Automatic quarantine for invoices that cannot be safely posted."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Sequence

from invoice_app.database import DatabaseConfigurationError, DatabaseSettings, connect
from invoice_app.invoice_models import InvoiceProposal
from invoice_app.access import require_permission
from invoice_app.review_drafts import lock_pending, finish_draft, terminal_path
from invoice_app.storage.sql_store import insert_returning, identifier_matches, lock_hint
from invoice_app.storage.base import StorageError


PROJECT_DIR = Path(__file__).resolve().parent.parent
INBOX_DIR = PROJECT_DIR / "data" / "inbox"


class InvoiceQuarantineError(RuntimeError):
    """A failure while moving and recording an invoice quarantine."""


@dataclass(frozen=True)
class QuarantineResult:
    """The committed result of a quarantine operation."""

    invoice_id: int
    stored_file_path: str
    issue_count: int


def quarantine_invoice(
    source_path: str | Path,
    *,
    original_file_name: str,
    issues: Sequence[str],
    proposal: InvoiceProposal | None = None,
    settings: DatabaseSettings | None = None,
    draft_id: str | None = None,
    draft_version: int | None = None,
) -> QuarantineResult:
    """Record a terminal outcome and a planned path without touching inventory."""

    require_permission("review")
    if draft_id is None:
        raise InvoiceQuarantineError("Save and load a durable draft before quarantine.")
    clean_issues = tuple(issue.strip()[:1000] for issue in issues if issue.strip())[:50]
    if not clean_issues:
        raise InvoiceQuarantineError("At least one quarantine issue is required.")

    source_file = _safe_inbox_file(source_path)
    supplier_name = _optional_text(proposal.supplier_name.value) if proposal else None
    invoice_number = _optional_text(proposal.invoice_number.value) if proposal else None
    invoice_date = _optional_date(proposal.invoice_date.value) if proposal else None

    try:
        connection = connect(settings)
    except (StorageError, DatabaseConfigurationError) as error:
        raise InvoiceQuarantineError(str(error)) from None
    try:
        cursor = connection.cursor()
        draft = lock_pending(cursor, draft_id, draft_version, path=source_file, proposal=proposal, settings=settings)
        original_file_name = draft.original_name
        target_file = Path(terminal_path(draft, "Quarantined"))
        supplier_id = _find_existing_supplier(cursor, supplier_name)
        invoice_id = insert_returning(cursor, "Invoices",
            "SupplierId, SupplierNameText, InvoiceNumber, InvoiceDate, OriginalFileName, StoredFilePath, Status",
            "?, ?, ?, ?, ?, ?, 'Quarantined'", "InvoiceId",
            supplier_id,
            supplier_name,
            invoice_number,
            invoice_date,
            original_file_name,
            str(target_file),
        )

        for issue in clean_issues:
            cursor.execute(
                "INSERT INTO dbo.ProcessingIssues "
                "(InvoiceId, IssueType, Description, DetectedValue) "
                "VALUES (?, 'Validation', ?, NULL)",
                invoice_id,
                issue[:1000],
            )

        finish_draft(cursor, draft, invoice_id, "Quarantined", str(target_file), issues=clean_issues)
        connection.commit()
        return QuarantineResult(
            invoice_id=invoice_id,
            stored_file_path=str(target_file),
            issue_count=len(clean_issues),
        )
    except Exception as error:
        try:
            connection.rollback()
        except Exception:
            pass
        if isinstance(error, InvoiceQuarantineError):
            raise
        if isinstance(error, StorageError):
            raise InvoiceQuarantineError(str(error)) from error
        raise InvoiceQuarantineError(
            "Quarantine did not return a confirmed result. Reload the saved draft before retrying; the file remains staged."
        ) from error
    finally:
        connection.close()


def _safe_inbox_file(source_path: str | Path) -> Path:
    inbox_root = INBOX_DIR.resolve()
    source_file = Path(source_path).resolve()
    if source_file.parent != inbox_root:
        raise InvoiceQuarantineError("Only files directly inside data/inbox may be quarantined.")
    if not source_file.is_file():
        raise InvoiceQuarantineError(f"Invoice file does not exist: {source_file.name}")
    return source_file


def _find_existing_supplier(cursor: Any, supplier_name: str | None) -> int | None:
    if not supplier_name:
        return None
    cursor.execute(
        f"SELECT SupplierId, SupplierName FROM dbo.Suppliers{lock_hint(cursor)}",
    )
    rows = identifier_matches([(r[0], r[1].strip()) for r in cursor], 1, supplier_name.strip(), "Supplier name")
    row = rows[0] if rows else None
    return None if row is None else int(row[0])


def _optional_text(value: str | None) -> str | None:
    return value if value and value.strip() else None


def _optional_date(value: str | None) -> date | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None
