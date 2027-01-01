"""Versioned review snapshots and retryable terminal file/history reconciliation."""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

from invoice_app.access import require_permission
from invoice_app.agent_run_history import record_agent_run
from invoice_app.database import connect
from invoice_app.document_reader import DocumentReadError, InvoiceReading, PageReading, source_file_hash
from invoice_app.invoice_agent import AgentRun
from invoice_app.invoice_models import InvoiceApproval, InvoiceProposal, validate_invoice_approval
from invoice_app.resource_limits import MAX_INVOICE_TEXT, MAX_PAGES, MAX_SNAPSHOT_BYTES
from invoice_app.storage.sql_store import LocalCursor, cursor_identity, lock_hint, select_limited
from invoice_app.storage.base import StorageError


DATA_DIR = Path(__file__).resolve().parent.parent / "data"
TERMINAL = {"Processed", "Duplicate", "Quarantined"}
_COLUMNS = ("DraftId, SourcePath, SourceHash, OriginalFileName, SnapshotJson, "
            "Status, Version, InvoiceId, TargetPath, FileReady, AgentRunId, Actor")


class DraftError(RuntimeError):
    """A draft must be reloaded or reconciliation retried before continuing."""


@dataclass(frozen=True)
class ReviewDraft:
    draft_id: str
    source_path: str
    source_hash: str
    original_name: str
    snapshot: dict
    status: str
    version: int
    invoice_id: int | None
    target_path: str | None
    file_ready: bool
    agent_run_id: int | None
    actor: str | None


def encode_snapshot(reading=None, agent_run=None, selected_products=None, new_product_lines=(), *, model=None):
    """Persist evidence/proposals and decisions, not UI events or full tool payloads."""
    if reading and (len(reading.pages) > MAX_PAGES or len(reading.text) > MAX_INVOICE_TEXT):
        raise DraftError("The reading exceeds the durable evidence limit.")
    run = None
    if agent_run:
        decisions = InvoiceApproval(approved=True, selected_products=selected_products or {},
                                    create_new_line_numbers=tuple(new_product_lines))
        issues = validate_invoice_approval(agent_run.proposal, decisions)
        if issues:
            raise DraftError("; ".join(issues))
        run = {
            "proposal": agent_run.proposal.model_dump(mode="json"),
            "raw_proposal": (agent_run.raw_proposal or agent_run.proposal).model_dump(mode="json"),
            "response_id": agent_run.response_id,
            "validation_issues": list(agent_run.validation_issues), "usage": agent_run.usage,
            "tools": [{"name": call.name[:100], "cached": call.cached,
                       "failed": bool(call.error), "started_at": call.started_at,
                       "completed_at": call.completed_at} for call in agent_run.tool_calls[:16]],
        }
    value = {
        "schema_version": 1, "model": model or os.getenv("OPENAI_MODEL", "")[:100],
        "pages": [{"page_number": page.page_number, "method": page.method, "text": page.text}
                  for page in reading.pages] if reading else [],
        "run": run, "selected_products": {str(k): v for k, v in (selected_products or {}).items()},
        "new_product_lines": list(new_product_lines), "ocr_attempted_pages": [],
    }
    return _snapshot_json(value)


def _snapshot_json(value):
    encoded = json.dumps(value, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
        raise DraftError("The draft exceeds the audit storage limit.")
    return encoded


def restore_snapshot(snapshot):
    if snapshot.get("schema_version") != 1:
        raise DraftError("This draft snapshot version is unsupported.")
    reading = InvoiceReading([PageReading(**page) for page in snapshot["pages"]]) if snapshot["pages"] else None
    saved_run = snapshot["run"]
    run = None if saved_run is None else AgentRun(
        proposal=InvoiceProposal.model_validate(saved_run["proposal"]),
        raw_proposal=InvoiceProposal.model_validate(saved_run["raw_proposal"]),
        response_id=saved_run["response_id"], tool_calls=(),
        validation_issues=tuple(saved_run["validation_issues"]), usage=saved_run["usage"],
    )
    return reading, run, {int(k): v for k, v in snapshot["selected_products"].items()}, tuple(snapshot["new_product_lines"])


@contextmanager
def draft_connection(settings=None):
    connection = None
    try:
        connection = connect(settings)
        yield connection
    except Exception as error:
        if connection is not None:
            try:
                connection.rollback()
            except Exception:
                pass  # Keep the safe public error even if the connection was lost.
        if isinstance(error, DraftError):
            raise
        if isinstance(error, StorageError):
            raise DraftError(str(error)) from None
        raise DraftError("Draft storage is unavailable. Check source selection, initialization, file locks or SQL migration 004; retry without extracting again.") from None
    finally:
        if connection is not None:
            connection.close()


def _from_row(row):
    if row is None:
        raise DraftError("The draft was not found.")
    values = list(row)
    values[0] = str(values[0])
    values[4] = json.loads(values[4])
    return ReviewDraft(*values)


def _read(cursor, draft_id, *, lock=False, settings=None):
    draft_id = str(UUID(str(draft_id)))
    hint = lock_hint(cursor) if lock else ""
    cursor.execute(f"SELECT {_COLUMNS} FROM dbo.ReviewDrafts{hint} WHERE DraftId = ?", draft_id)
    draft = _from_row(cursor.fetchone())
    identity = draft.snapshot.get("source_identity")
    if identity != cursor_identity(cursor, settings):
        # Legacy SQL drafts predate source binding. They can only be resumed in
        # the retained SQL backend and become bound on their next saved revision.
        if identity is not None or isinstance(cursor, LocalCursor):
            raise DraftError("This draft belongs to a different inventory source/version. Restore its original source.")
    return draft


def load_draft(draft_id, settings=None):
    require_permission("read")
    with draft_connection(settings) as connection:
        return _read(connection.cursor(), draft_id, settings=settings)


def list_drafts(settings=None, *, recovery=False):
    require_permission("read")
    where = "Status IN ('Uploaded', 'PendingReview')"
    if recovery:
        where = "Status IN ('Processed', 'Duplicate', 'Quarantined') AND (FileReady = 0 OR AgentRunId IS NULL)"
    with draft_connection(settings) as connection:
        cursor = connection.cursor()
        select_limited(cursor, _COLUMNS, f"FROM dbo.ReviewDrafts WHERE {where} ORDER BY UpdatedAt DESC", 100)
        return [_from_row(row) for row in cursor.fetchall()]


def unregistered_inbox_files(settings=None):
    """Bounded recovery for interruption between upload write and draft insertion."""
    require_permission("review")
    with draft_connection(settings) as connection:
        cursor = connection.cursor()
        inbox = DATA_DIR / "inbox"
        found = []
        if not inbox.is_dir():
            return found
        # Inspect at most 100 directory entries per explicit recovery pass.
        from itertools import islice
        for path in islice(inbox.iterdir(), 100):
            if path.suffix.lower() not in {".pdf", ".png", ".jpg", ".jpeg"} or not path.is_file():
                continue
            cursor.execute("SELECT DraftId FROM dbo.ReviewDrafts WHERE SourcePath = ?", str(path.resolve()))
            if cursor.fetchone() is None:
                found.append(path)
        return found


def source_file(path):
    source = Path(path).resolve()
    if source.parent != (DATA_DIR / "inbox").resolve() or not source.is_file():
        raise DraftError("The source must be a file directly in data/inbox.")
    return source


def file_hash(path):
    try:
        return source_file_hash(path)
    except DocumentReadError as error:
        raise DraftError(str(error)) from error


def create_draft(path, original_name, *, reading=None, agent_run=None, settings=None):
    actor = require_permission("review")
    source = source_file(path)
    digest = file_hash(source)
    encoded = encode_snapshot(reading, agent_run)
    draft_id = str(uuid4())
    original_name = Path(original_name.replace("\\", "/")).name[:260]
    with draft_connection(settings) as connection:
        cursor = connection.cursor()
        # A retry after a lost SQL acknowledgement must reuse the source's draft.
        snapshot = json.loads(encoded)
        snapshot["source_identity"] = cursor_identity(cursor, settings)
        encoded = _snapshot_json(snapshot)
        cursor.execute(f"SELECT {_COLUMNS} FROM dbo.ReviewDrafts{lock_hint(cursor)} WHERE SourcePath = ?", str(source))
        existing = cursor.fetchone()
        if existing:
            draft = _from_row(existing)
            if draft.source_hash != digest or draft.snapshot.get("source_identity", cursor_identity(cursor, settings)) != cursor_identity(cursor, settings):
                raise DraftError("The saved source has changed; it cannot be reused.")
            return draft
        cursor.execute("INSERT INTO dbo.ReviewDrafts "
                       "(DraftId, SourcePath, SourceHash, OriginalFileName, SnapshotJson, Actor, Status) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", draft_id, str(source), digest, original_name,
                       encoded, actor, "PendingReview" if agent_run else "Uploaded")
        connection.commit()
    return load_draft(draft_id, settings)


def save_draft(draft_id, version, *, reading, agent_run, selected_products=None, new_product_lines=(), model_name=None, settings=None):
    actor = require_permission("review")
    with draft_connection(settings) as connection:
        cursor = connection.cursor()
        draft = lock_pending(cursor, draft_id, version, settings=settings)
        encoded = encode_snapshot(reading, agent_run, selected_products, new_product_lines,
                                  model=model_name or draft.snapshot.get("model"))
        snapshot = json.loads(encoded)
        snapshot["source_identity"] = cursor_identity(cursor, settings)
        snapshot["ocr_attempted_pages"] = draft.snapshot.get("ocr_attempted_pages", [])
        encoded = _snapshot_json(snapshot)
        cursor.execute("UPDATE dbo.ReviewDrafts SET SnapshotJson = ?, Actor = ?, Status = ?, "
                       "Version = Version + 1, UpdatedAt = SYSUTCDATETIME() WHERE DraftId = ?",
                       encoded, actor, "PendingReview" if agent_run else "Uploaded", draft.draft_id)
        connection.commit()
    return load_draft(draft_id, settings)


def reserve_ocr_retry(draft_id, version, page_number, settings=None):
    """Record an attempt before OCR, so restarting cannot reset the page budget."""
    actor = require_permission("review")
    if type(page_number) is not int or not 1 <= page_number <= MAX_PAGES:
        raise DraftError("The OCR retry page is invalid.")
    with draft_connection(settings) as connection:
        cursor = connection.cursor()
        draft = lock_pending(cursor, draft_id, version, settings=settings)
        snapshot = dict(draft.snapshot)
        attempted = set(snapshot.get("ocr_attempted_pages", []))
        if page_number in attempted:
            raise DraftError("The extra OCR attempt for this page has already been used.")
        attempted.add(page_number)
        snapshot["ocr_attempted_pages"] = sorted(attempted)
        cursor.execute("UPDATE dbo.ReviewDrafts SET SnapshotJson = ?, Actor = ?, Version = Version + 1, "
                       "UpdatedAt = SYSUTCDATETIME() WHERE DraftId = ?", _snapshot_json(snapshot), actor, draft.draft_id)
        connection.commit()
    return version + 1


def lock_pending(cursor, draft_id, version=None, *, path=None, proposal=None, approval=None, settings=None):
    """Hold this row until the inventory/quarantine transaction commits or rolls back."""
    draft = _read(cursor, draft_id, lock=True, settings=settings)
    if draft.status in TERMINAL or (version is not None and draft.version != version):
        raise DraftError("The draft changed or already completed. Reload it before acting.")
    if (proposal is not None or approval is not None) and not draft.snapshot.get("source_identity"):
        raise DraftError("Save and reload this legacy review to bind its inventory source before a terminal action.")
    source = source_file(draft.source_path)
    if (path is not None and source != Path(path).resolve()) or file_hash(source) != draft.source_hash:
        raise DraftError("The source file no longer matches this draft.")
    if proposal is not None:
        _, saved_run, selected, new_lines = restore_snapshot(draft.snapshot)
        if saved_run is None or saved_run.proposal != proposal:
            raise DraftError("The proposal differs from the saved review. Save and reload it first.")
        if approval is not None and (selected != dict(approval.selected_products) or set(new_lines) != set(approval.create_new_line_numbers)):
            raise DraftError("The reviewer choices differ from the saved draft.")
    return draft


def terminal_path(draft, status):
    folder = "quarantine" if status == "Quarantined" else "processed"
    return str((DATA_DIR / folder / (draft.draft_id + Path(draft.source_path).suffix.lower())).resolve())


def finish_draft(cursor, draft, invoice_id, status, target, *, issues=(), line_count=0, created_internal_skus=(), duplicate_of_invoice_id=None):
    snapshot = dict(draft.snapshot)
    snapshot["terminal_issues"] = [str(issue)[:1000] for issue in issues[:50]]
    snapshot["terminal_result"] = {"line_count": line_count, "created_internal_skus": list(created_internal_skus),
                                   "duplicate_of_invoice_id": duplicate_of_invoice_id}
    cursor.execute("UPDATE dbo.ReviewDrafts SET Status = ?, InvoiceId = ?, TargetPath = ?, "
                   "SnapshotJson = ?, Actor = ?, Version = Version + 1, UpdatedAt = SYSUTCDATETIME() WHERE DraftId = ?",
                   status, invoice_id, target, _snapshot_json(snapshot),
                   require_permission("post" if status in {"Processed", "Duplicate"} else "review"), draft.draft_id)


def reconcile_file(draft):
    """SQL has committed. A rename is separately retryable, never a stock action."""
    if draft.status not in TERMINAL or draft.target_path is None:
        raise DraftError("Only a saved terminal outcome can move a staged file.")
    source = Path(draft.source_path).resolve()
    target = Path(draft.target_path).resolve()
    if source.parent != (DATA_DIR / "inbox").resolve() or str(target) != terminal_path(draft, draft.status):
        raise DraftError("Reconciliation paths are outside the staged file contract.")
    if target.is_file():
        if file_hash(target) != draft.source_hash:
            raise DraftError("The destination hash differs. Preserve both files for investigation.")
        if source.exists():
            raise DraftError("Both staged paths exist. Preserve both files for investigation.")
        return
    if not source.is_file() or file_hash(source) != draft.source_hash:
        raise DraftError("The staged source is missing or changed. Restore it before reconciliation.")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        # Row locking serializes application reconcilers. Never replace an existing target.
        source.rename(target)
    except OSError:
        raise DraftError("File movement failed. Check folder permissions or file locks and retry recovery.") from None


def reconcile_draft(draft_id, settings=None):
    require_permission("review")
    warnings = []
    # Keep each file/history phase independent so one failure does not prevent the other.
    for phase in ("file", "history"):
        try:
            with draft_connection(settings) as connection:
                cursor = connection.cursor()
                draft = _read(cursor, draft_id, lock=True, settings=settings)
                if draft.status not in TERMINAL:
                    return ()
                if phase == "file":
                    reconcile_file(draft)
                    cursor.execute("UPDATE dbo.ReviewDrafts SET FileReady = 1, UpdatedAt = SYSUTCDATETIME() WHERE DraftId = ?", draft.draft_id)
                elif draft.agent_run_id is None:
                    _, run, _, _ = restore_snapshot(draft.snapshot)
                    run_id = record_agent_run(run, invoice_id=draft.invoice_id, final_status=draft.status,
                                              error_text="; ".join(draft.snapshot.get("terminal_issues", [])),
                                              cursor=cursor, model_name=draft.snapshot.get("model"),
                                              tool_summary=(draft.snapshot.get("run") or {}).get("tools", []))
                    cursor.execute("UPDATE dbo.ReviewDrafts SET AgentRunId = ?, UpdatedAt = SYSUTCDATETIME() WHERE DraftId = ?", run_id, draft.draft_id)
                connection.commit()
        except Exception as error:
            detail = f" {error}" if isinstance(error, DraftError) else ""
            warnings.append(f"Inventory outcome is saved; {phase} reconciliation is pending.{detail} Retry recovery; do not re-extract or repost.")
    return tuple(warnings)
