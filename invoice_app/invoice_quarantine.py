"""Automatic quarantine for invoices that cannot be safely posted."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Sequence
from uuid import uuid4

from invoice_app.database import DatabaseSettings, connect
from invoice_app.invoice_models import InvoiceProposal


PROJECT_DIR = Path(__file__).resolve().parent.parent
INBOX_DIR = PROJECT_DIR / "data" / "inbox"
QUARANTINE_DIR = PROJECT_DIR / "data" / "quarantine"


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
) -> QuarantineResult:
    """Move an inbox invoice and log issues without touching inventory tables."""

    clean_issues = tuple(issue.strip() for issue in issues if issue.strip())
    if not clean_issues:
        raise InvoiceQuarantineError("At least one quarantine issue is required.")

    source_file = _safe_inbox_file(source_path)
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    target_file = QUARANTINE_DIR / (
        f"{source_file.stem}_quarantined_{uuid4().hex[:8]}{source_file.suffix}"
    )

    supplier_name = _optional_text(proposal.supplier_name.value) if proposal else None
    invoice_number = _optional_text(proposal.invoice_number.value) if proposal else None
    invoice_date = _optional_date(proposal.invoice_date.value) if proposal else None

    connection = connect(settings)
    moved = False
    try:
        cursor = connection.cursor()
        supplier_id = _find_existing_supplier(cursor, supplier_name)
        cursor.execute(
            "INSERT INTO dbo.Invoices "
            "(SupplierId, SupplierNameText, InvoiceNumber, InvoiceDate, "
            "OriginalFileName, StoredFilePath, Status) "
            "OUTPUT INSERTED.InvoiceId "
            "VALUES (?, ?, ?, ?, ?, ?, N'Quarantined')",
            supplier_id,
            supplier_name,
            invoice_number,
            invoice_date,
            original_file_name,
            str(target_file),
        )
        invoice_id = int(cursor.fetchone()[0])

        for issue in clean_issues:
            cursor.execute(
                "INSERT INTO dbo.ProcessingIssues "
                "(InvoiceId, IssueType, Description, DetectedValue) "
                "VALUES (?, N'Validation', ?, NULL)",
                invoice_id,
                issue[:1000],
            )

        source_file.replace(target_file)
        moved = True
        connection.commit()
        return QuarantineResult(
            invoice_id=invoice_id,
            stored_file_path=str(target_file),
            issue_count=len(clean_issues),
        )
    except Exception as error:
        connection.rollback()
        if moved and target_file.exists() and not source_file.exists():
            try:
                target_file.replace(source_file)
            except OSError as move_back_error:
                raise InvoiceQuarantineError(
                    "Quarantine failed and the file could not be restored to the inbox."
                ) from move_back_error
        if isinstance(error, InvoiceQuarantineError):
            raise
        raise InvoiceQuarantineError(
            "Quarantine failed; no inventory changes were made."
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
        "SELECT SupplierId FROM dbo.Suppliers "
        "WHERE LOWER(LTRIM(RTRIM(SupplierName))) = LOWER(LTRIM(RTRIM(?)))",
        supplier_name,
    )
    row = cursor.fetchone()
    return None if row is None else int(row[0])


def _optional_text(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


def _optional_date(value: str | None) -> date | None:
    text = _optional_text(value)
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None
