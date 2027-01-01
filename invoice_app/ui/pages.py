"""Inventory, history and source settings; reads use the selected store."""
from importlib.util import find_spec
import os
from pathlib import Path
from nicegui import ui
from invoice_app.access import require_permission
from invoice_app.inventory_views import load_invoice_details
from invoice_app.review_drafts import DraftError, list_drafts
from invoice_app.storage.base import StorageSettings, get_store, using_store


def table(rows, **kwargs):
    if not rows:
        ui.label("No records to show.").classes("muted")
        return None
    columns = [{"name": f"c{i}", "label": key, "field": key, "align": "left", "sortable": True}
               for i, key in enumerate(rows[0])]
    return ui.table(rows=rows, columns=columns, pagination=20, **kwargs).classes("w-full").props("flat bordered wrap-cells")


def render_inventory(session):
    ui.label("Inventory").classes("text-3xl font-bold")
    ui.label("Up to 200 active products · JOD · quantities and costs are shown exactly as stored.").classes("muted")
    session.button("Refresh inventory", session.load_rows, icon="refresh")
    if session.pending_records or session.busy == "Loading records":
        ui.label("Loading inventory…").props("role=status")
    else:
        table(session.rows, row_key="Internal SKU")


def render_history(session):
    ui.label("History").classes("text-3xl font-bold")
    ui.label("Up to 200 recent invoices. Select one to see its recorded lines and issues.").classes("muted")
    session.button("Refresh history", session.load_rows, icon="refresh")
    async def selected(event):
        if event.selection:
            invoice_id = int(event.selection[0]["ID"])
            await session.perform("Loading invoice details", load_invoice_details, invoice_id,
                                  settings=session.source, accept=lambda value: setattr(session, "details", (invoice_id, value)))
    if session.pending_records or session.busy == "Loading records":
        ui.label("Loading history…").props("role=status")
    else:
        history_table = table(session.rows, row_key="ID", selection="single", on_select=selected)
        if history_table is not None and session.details:
            history_table.selected = [row for row in session.rows if int(row["ID"]) == session.details[0]]
    if session.details:
        invoice_id, (lines, issues) = session.details
        ui.label(f"Invoice {invoice_id}").classes("text-xl font-bold")
        table(lines)
        ui.label("Recorded issues").classes("font-bold")
        table(issues)


def render_settings(session):
    ui.label("Settings").classes("text-3xl font-bold")
    ui.label("Choose an existing inventory for this browser session. Restarting returns to the configured source.").classes("muted")
    with ui.card().classes("w-full max-w-3xl"):
        ui.label("Invoice model").classes("text-lg font-bold")
        ui.label(os.getenv("OPENAI_MODEL", "").strip() or "No model configured. Set OPENAI_MODEL before analysis.")
        ui.label("OpenAI Responses API · credentials are configured outside the UI.").classes("muted")
    with ui.card().classes("w-full max-w-3xl"):
        ui.label("Inventory source").classes("text-lg font-bold")
        options = {"sqlite": "SQLite", "json": "JSON"}
        if find_spec("openpyxl"):
            options["excel"] = "Excel"
        if find_spec("pyodbc"):
            options["sqlserver"] = "SQL Server"
        active = session.source.identity.split(":", 1)[0] if session.source else "sqlite"
        source = ui.select(options, label="Source", value=active if active in options else "sqlite").classes("w-full")
        path = ui.input("Local file path", value=str(getattr(session.source, "path", "") or ""),
                        placeholder="data/inventory.sqlite3").classes("w-full")
        ui.label("Excel needs requirements-excel.txt; SQL Server needs requirements-sqlserver.txt and existing SQL configuration. SQL credentials are never displayed.").classes("muted")
        ui.label("JSON and Excel support one local writer. Selection never creates or converts inventory files.").classes("muted")
        async def select():
            kind, entered_path = source.value, (path.value or "").strip()
            def verify():
                require_permission("review")
                if kind != "sqlserver" and not entered_path:
                    raise DraftError("Enter an existing local inventory file path.")
                candidate = get_store(StorageSettings(kind, None if kind == "sqlserver" else Path(entered_path)))
                switching = session.source is None or candidate.identity != session.source.identity
                if switching:
                    if session.draft and (session.draft.workflow_result is None or session.edits or session.draft.persistence_error):
                        raise DraftError("Finish or quarantine the open review before changing its source.")
                    current_path = getattr(session.source, "path", None)
                    if session.source and (current_path is None or current_path.exists()) and list_drafts(settings=session.source):
                        raise DraftError("The active source has pending saved reviews. Finish or quarantine them before switching.")
                # Bounded reads only. No setup, inventory changes or migration.
                with using_store(candidate):
                    candidate.inventory(limit=1)
                    candidate.history(limit=1)
                    list_drafts(settings=candidate)
                return candidate
            def accept(candidate):
                same_source = session.source is not None and session.source.identity == candidate.identity
                session.source = candidate
                if not same_source:
                    session.set_draft(None)
                    session.saved, session.recovery, session.orphans = [], [], []
                session.rows, session.details = [], None
                ui.notify("Source verified and selected for this session.", type="positive")
            await session.perform("Verifying inventory source", verify, accept=accept)
        session.button("Verify and use source", select, primary=True, icon="check_circle")
