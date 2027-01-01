"""Client-owned NiceGUI workbench using the existing deterministic workflow."""
from base64 import b64encode
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import asyncio
import logging
from pathlib import Path

from nicegui import events, run, ui

from invoice_app.access import AccessDenied, nicegui_access, require_permission
from invoice_app.database import DatabaseConfigurationError
from invoice_app import invoice_review as review
from invoice_app.inventory_views import InventoryViewError
from invoice_app.review_drafts import (
    DraftError, create_draft, list_drafts, reconcile_draft, source_file, unregistered_inbox_files,
)
from invoice_app.storage.base import StorageError, get_store, using_store
from invoice_app.resource_limits import MAX_FILE_BYTES
from invoice_app.ui.pages import render_history, render_inventory, render_settings, table


STYLE = """
body, .nicegui-content {background:#F7F7F8; color:#20242c;
  font-family:'Helvetica Neue',Helvetica,Arial,sans-serif;}
.nicegui-content {max-width:1600px; margin:auto; padding:28px; gap:24px;}
.q-header {background:#FFFFFF; color:#20242c; border-bottom:1px solid #dfe1e5;}
.q-card {box-shadow:none; border:1px solid #dfe1e5; border-radius:8px; padding:24px;}
.q-btn {text-transform:none; font-weight:600;}
.q-field, .q-table {font-variant-numeric:tabular-nums;}
.q-tab {text-transform:none; min-height:54px;}
.q-stepper {box-shadow:none; border:1px solid #dfe1e5; width:100%;}
.source-panel {min-width:0; width:38%;}
.review-panel {min-width:0; flex:1;}
.muted {color:#596273;}
@media(max-width:1000px) {.source-panel,.review-panel {width:100%; flex:auto;}
  .nicegui-content {padding:16px;} .q-card {padding:16px;}}
"""


class Workbench:
    def __init__(self):
        self.source = None
        self.draft = None
        self.lock = asyncio.Lock()
        self.busy = ""
        self.stage = ""
        self.error = ""
        self.notice = ""
        self.stale = False
        self.edits = {}
        self.saved = []
        self.recovery = []
        self.orphans = []
        self.preview = None
        self.view = "Workbench"
        self.rows = []
        self.details = None
        self.activity_version = None
        self.client = nullcontext()
        self.pending_records = False

    def call(self, function, *args, **kwargs):
        # Executor threads do not inherit ContextVars: bind IN the worker.
        with nicegui_access(), using_store(self.source):
            require_permission("read")
            return function(*args, **kwargs)

    async def perform(self, label, function, *args, accept=None, **kwargs):
        if self.lock.locked():
            with self.client:
                ui.notify("Wait for the current action to finish.", type="warning")
            return
        async with self.lock:
            self.busy, self.error, self.notice = label, "", ""
            self.draw.refresh()
            try:
                result = await run.io_bound(self.call, function, *args, **kwargs)
                if accept:
                    # Controls are rebuilt while work runs. Their old event slot
                    # may be gone; completion feedback belongs to the live page.
                    with self.client:
                        accept(result)
            except (DraftError, StorageError, InventoryViewError, AccessDenied, DatabaseConfigurationError) as error:
                self.error = str(error)
                with self.client:
                    ui.notify(self.error, type="negative")
            except Exception:
                logging.getLogger(__name__).exception("Workbench action failed")
                self.error = "The action did not return a confirmed result. Reload the saved review before trying again."
                if self.draft:
                    self.stale = True
            finally:
                if self.draft and self.draft.workflow_error:
                    self.stale = True
                self.busy = self.stage = ""
                self.draw.refresh()

    @contextmanager
    def working(self, message):
        self.stage = message
        try:
            yield
        finally:
            self.stage = ""

    async def open(self):
        self.client = ui.context.client
        ui.colors(primary="#002FA7", warning="#805500", positive="#176a39")
        ui.add_css(STYLE)
        with ui.header().classes("items-center px-7 gap-3"):
            ui.icon("receipt_long", size="28px").classes("text-primary")
            ui.label("Invoice Workbench").classes("text-lg font-bold")
            ui.space()
            ui.label("Local workspace").classes("muted")
        with ui.tabs(value="Workbench", on_change=self.change_view).classes("w-full bg-white"):
            for label, icon in (("Workbench", "fact_check"), ("Inventory", "inventory_2"),
                                ("History", "history"), ("Settings", "settings")):
                ui.tab(label, icon=icon)
        self.draw()
        # These timers display recorded state and check freshness; no fake progress.
        ui.timer(0.5, self.tick)
        ui.timer(5, self.check_version)
        await self.perform("Loading source configuration", get_store, accept=lambda value: setattr(self, "source", value))

    async def change_view(self, event):
        requested_view = event.value
        self.view = requested_view
        self.rows, self.details = [], None
        self.pending_records = requested_view in {"Inventory", "History"} and self.source is not None
        self.draw.refresh()
        if self.pending_records:
            # Navigation stays responsive while the action finishes. Do not drop
            # the requested read or display an unqueried table as empty.
            async with self.lock:
                pass
            if self.view == requested_view:
                self.pending_records = False
                await self.load_rows()

    async def load_rows(self):
        requested_view = self.view
        method = self.source.inventory if requested_view == "Inventory" else self.source.history
        def accept(value):
            if self.view == requested_view:
                self.rows = value
        await self.perform("Loading records", method, accept=accept)

    def tick(self):
        version = (self.busy, self.stage, len(self.draft.events) if self.draft else 0)
        if version != self.activity_version:
            self.activity_version = version
            self.activity.refresh()

    async def check_version(self):
        if self.lock.locked() or self.draft is None or self.draft.workflow_result or self.stale:
            return
        async with self.lock:
            try:
                saved = await run.io_bound(self.call, self.source.load_draft, self.draft.draft_id)
                if saved.version != self.draft.draft_version or saved.status not in {"Uploaded", "PendingReview"}:
                    self.stale = True
                    self.draw.refresh()
            except Exception:
                self.stale = True
                self.draw.refresh()

    @ui.refreshable
    def draw(self):
        with ui.column().classes("w-full gap-5"):
            if self.source:
                ui.label(f"Active source: {self.source.identity}").classes("muted break-all")
            if self.error:
                ui.label(self.error).classes("text-negative").props('role=alert')
            if self.notice:
                ui.label(self.notice).classes("text-positive").props('role=status')
            if self.source is None and self.view != "Settings":
                ui.label("Open Settings to select and verify an existing inventory source.")
            elif self.view == "Workbench":
                self.render_workbench()
            elif self.view == "Inventory":
                render_inventory(self)
            elif self.view == "History":
                render_history(self)
            else:
                render_settings(self)
            self.activity()

    def button(self, text, action, *, enabled=True, primary=False, icon=None):
        button = ui.button(text, on_click=action, icon=icon)
        if not primary:
            button.props("outline")
        button.set_enabled(enabled and not self.busy)
        return button

    @ui.refreshable
    def activity(self):
        with ui.expansion("Agent activity", icon="bolt", value=bool(self.busy)).classes("w-full bg-white"):
            if self.busy:
                with ui.row().classes("items-center"):
                    ui.spinner(size="sm")
                    ui.label(self.stage or self.busy).props('role=status aria-live=polite')
            recorded = list(self.draft.events) if self.draft else []
            if not recorded:
                ui.label("No recorded activity yet.").classes("muted")
            for event in reversed(recorded):
                with ui.expansion(f"{event['title']} · {event['status']}").classes("w-full"):
                    ui.label(f"{event.get('started_at', '')} → {event.get('completed_at', '')} UTC").classes("muted")
                    # Invoice and tool content is escaped text, never Markdown.
                    ui.label(str(event.get("details", ""))).classes("whitespace-pre-wrap break-all")

    def render_workbench(self):
        ui.label("Review an invoice").classes("text-3xl font-bold")
        ui.label("Check the source, resolve each line, then approve the complete invoice.").classes("muted")
        draft = self.draft
        if draft and draft.workflow_result:
            step = "Complete"
        elif draft and (draft.agent_run is None or self.busy in {"Analyzing invoice", "Retrying extraction"}):
            step = "Analyze"
        else:
            step = "Review" if draft else "Upload"
        with ui.stepper(value=step).props("flat"):
            for name, description in (("Upload", "Choose an invoice"), ("Analyze", "Read text and extract fields"),
                                      ("Review", "Check evidence and catalog matches"), ("Complete", "See the saved outcome")):
                with ui.step(name):
                    ui.label(description).classes("muted")
        with ui.card().classes("w-full"):
            ui.label("Upload invoice").classes("text-lg font-bold")
            ui.label("PDF, PNG or JPEG · maximum 25 MB. Analysis uses the configured OpenAI model.").classes("muted")
            upload = ui.upload(on_upload=self.upload, on_rejected=lambda: ui.notify("Choose one supported file up to 25 MB.", type="warning"),
                               auto_upload=True, max_files=1, max_file_size=MAX_FILE_BYTES).props("accept=.pdf,.png,.jpg,.jpeg").classes("w-full")
            upload.set_enabled(not self.busy and (draft is None or draft.workflow_result is not None))
            self.button("Saved reviews and recovery", self.load_saved, icon="restore")
            self.render_saved()
        if not draft:
            ui.label("Upload an invoice or open a saved review to begin.").classes("muted")
            return
        ui.label(draft.original_name).classes("text-xl font-bold break-all")
        if self.stale:
            ui.label("This review changed elsewhere or could not be checked. Reload it before continuing.").classes("text-negative")
        for message in (draft.persistence_error, draft.read_error, draft.agent_error, draft.workflow_error):
            if message:
                ui.label(message).classes("text-negative whitespace-pre-wrap")
        with ui.row():
            self.button("Reload saved review", lambda: self.restore(draft.draft_id))
            if draft.persistence_error:
                self.button("Retry saving review", self.save_again, enabled=not self.stale)
        if self.edits or draft.persistence_error:
            ui.label("Reloading discards unsaved corrections and restores the last saved version.").classes("text-warning")
        if draft.workflow_result:
            self.render_result()
            return
        if draft.agent_run is None:
            self.button("Analyze invoice", self.analyze, primary=True,
                        enabled=not self.stale and not draft.persistence_error)
            return
        result = draft.agent_run
        duplicate = (draft.duplicate_result or {}).get("is_duplicate")
        if duplicate:
            ui.label("This supplier and invoice number were already processed. Approval is disabled.").classes("text-warning")
        for issue in (*result.validation_issues, *dict.fromkeys(draft.lookup_errors)):
            ui.label(issue).classes("text-negative")
        with ui.row().classes("w-full gap-6 items-start"):
            with ui.column().classes("source-panel"):
                self.render_source()
            with ui.column().classes("review-panel"):
                with ui.card().classes("w-full"):
                    ui.label("Invoice details").classes("text-lg font-bold")
                    for name, label in (("supplier_name", "Supplier"), ("invoice_number", "Invoice number"),
                                        ("invoice_date", "Date (YYYY-MM-DD)"), ("subtotal", "Subtotal (JOD)"),
                                        ("tax", "Tax (JOD)"), ("total", "Total (JOD)")):
                        field = getattr(result.proposal, name)
                        if field is not None:
                            self.field_input(name, label, field)
                ui.label("Invoice lines").classes("text-xl font-bold")
                for item in result.proposal.items:
                    self.render_line(item)
                with ui.card().classes("w-full"):
                    ui.label("Save corrections before approving. Source evidence is retained and checked again.").classes("muted")
                    self.button("Save corrections and recheck", self.save_corrections, enabled=not self.stale and not draft.persistence_error)
                    self.button("Retry extraction", lambda: self.act("Retrying extraction", review.retry_extraction, busy=self.working),
                                enabled=not self.edits and not self.stale and not draft.persistence_error)
                    self.button("Refresh catalog checks", lambda: self.act("Checking catalog", review.catalog_checks, draft.agent_run.proposal),
                                enabled=not self.edits and not self.stale)
                    try:
                        ready = self.call(review.draft_posting_ready, draft, draft.agent_run)
                    except (AccessDenied, StorageError, DraftError):
                        ready = False
                    self.approval = self.button("Approve and post invoice", self.approve, primary=True, icon="check_circle",
                                                enabled=ready and not self.edits and not self.stale)
                    if not ready or self.edits or self.stale:
                        ui.label("Resolve all warnings, save corrections and reload stale reviews before approval.").classes("muted")
                    if duplicate:
                        self.button("Record duplicate and close", lambda: self.approve(duplicate=True),
                                    enabled=not result.validation_issues and not draft.lookup_errors and not draft.persistence_error and not self.stale and not self.edits)
                    self.button("Quarantine whole invoice", self.confirm_quarantine,
                                enabled=not self.stale and not self.edits and not draft.persistence_error)

    def field_input(self, key, label, field):
        def changed(event):
            self.edits[key] = event.value or ""
            if hasattr(self, "approval"):
                self.approval.disable()
        control = ui.input(label, value=self.edits.get(key, field.value or ""), on_change=changed).props("outlined maxlength=2000").classes("w-full")
        control.set_enabled(not self.busy and not self.stale and not self.draft.persistence_error)
        if field.evidence:
            ui.label(f"Page {field.page or '?'}: {field.evidence}").classes("text-xs muted whitespace-pre-wrap")

    def render_line(self, item):
        draft, number = self.draft, item.line_number
        match = review.line_match(draft, number)
        selected = draft.selected_product_details.get(number)
        if number in draft.selected_products:
            status = "Reviewer selected"
        elif number in draft.new_product_lines:
            status = "New product on approval"
        else:
            status = f"Matched by {match.match_type}" if match.product else match.status.replace("_", " ")
        with ui.card().classes("w-full"):
            with ui.row().classes("w-full items-center"):
                ui.label(f"{number:02d} · {item.product_name.value or 'Unresolved item'}").classes("font-bold")
                ui.badge(status, color="primary")
            product = selected or match.product
            if product:
                ui.label(f"{product.product_name} · {product.internal_sku}")
            elif number in draft.selected_products:
                ui.label(f"Saved product {draft.selected_products[number]} · rechecked on approval")
            ui.label("Match evidence: " + (", ".join(match.matching_fields) or "No exact identifier or name match")).classes("muted")
            if match.issue:
                ui.label(match.issue).classes("text-negative")
            for error in match.lookup_errors:
                ui.label(error).classes("text-negative")
            for name, label in (("product_name", "Description"), ("supplier_sku", "Supplier SKU"),
                                ("barcode", "Barcode"), ("quantity", "Quantity"), ("unit_purchase_cost", "Unit cost (JOD)")):
                self.field_input(f"{number}.{name}", label, getattr(item, name))
            editable = not self.stale and not self.edits and not draft.persistence_error
            if match.status in {"unmatched", "ambiguous"} or (match.status == "matched" and match.match_type == "exact product name"):
                query = ui.input("Search catalog", placeholder="Name, internal SKU or barcode").classes("w-full")
                self.button("Search", lambda: self.act("Searching catalog", review.search_line_catalog, number, query.value or ""), enabled=editable)
                products = review.compatible_products(draft.catalog_search_results.get(number, list(match.candidates)), item.barcode.value)
                if products:
                    options = {p.product_id: f"{p.product_name} · {p.internal_sku}" for p in products}
                    choice = ui.select(options, label="Catalog product").classes("w-full")
                    async def choose():
                        product = next((p for p in products if p.product_id == choice.value), None)
                        if product:
                            await self.act("Saving catalog choice", review.resolve_line, number, product)
                    self.button("Use selected product", choose, enabled=editable)
                if match.status == "unmatched":
                    self.button("Create new product on approval", lambda: self.act("Saving new product choice", review.request_new_product, number, item.product_name.value or ""), enabled=editable)
            if number in draft.selected_products or number in draft.new_product_lines:
                self.button("Clear catalog choice", lambda: self.act("Clearing choice", review.clear_line_choice, number), enabled=editable)

    def render_source(self):
        with ui.card().classes("w-full"):
            ui.label("Original & evidence").classes("text-lg font-bold")
            count = len(self.draft.reading.pages) if self.draft.reading else 1
            page_choice = ui.select(list(range(1, count + 1)), value=1, label="Original page").classes("w-full")
            self.button("Show original page", lambda: self.show_original(page_choice.value), icon="description")
            if self.preview:
                mime, data = self.preview
                ui.image(f"data:{mime};base64,{data}").props('alt="Original invoice page"').classes("w-full")
            reading = self.draft.reading
            if reading:
                ui.label("Extracted source text").classes("font-bold")
                for page in reading.pages:
                    with ui.expansion(f"Page {page.page_number} · {page.method}", value=page.page_number == 1).classes("w-full"):
                        ui.label(page.text).classes("whitespace-pre-wrap break-all")
                if reading.unreadable_pages:
                    ui.label(f"Unreadable pages: {reading.unreadable_pages}").classes("text-negative")

    async def show_original(self, page_number=1):
        def read():
            self.source.load_draft(self.draft.draft_id)
            path = source_file(self.draft.stored_path)
            if path.stat().st_size > MAX_FILE_BYTES:
                raise DraftError("The source exceeds the file size limit.")
            with path.open("rb") as handle:
                data = handle.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES:
                raise DraftError("The source exceeds the file size limit.")
            if sha256(data).hexdigest() != self.draft.signature:
                raise DraftError("The source changed. Reload the saved review.")
            if path.suffix.lower() == ".pdf":
                import pymupdf
                with pymupdf.open(stream=data, filetype="pdf") as document:
                    page = document.load_page(int(page_number) - 1)
                    # Bounded image; no shared static route or embedded PDF scripts.
                    scale = min(1400 / max(page.rect.width, page.rect.height), 2)
                    data = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
                mime = "image/png"
            else:
                mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}[path.suffix.lower()]
            return mime, b64encode(data).decode("ascii")
        await self.perform("Loading original invoice", read, accept=lambda value: setattr(self, "preview", value))

    async def upload(self, event: events.UploadEventArguments):
        if self.lock.locked():
            return
        if event.file.size() > MAX_FILE_BYTES:
            ui.notify("This file exceeds 25 MB.", type="negative")
            return
        content = await event.file.read()
        signature = sha256(content).hexdigest()
        if review.upload_action(self.draft, signature) != "new":
            ui.notify("Finish the current review or use its retry actions.", type="warning")
            return
        await self.perform("Saving upload", review.start_invoice_review, event.file.name, content, signature, accept=self.set_draft)

    def set_draft(self, draft):
        self.draft, self.stale, self.edits, self.preview = draft, False, {}, None

    async def analyze(self):
        if self.draft and not self.edits and not self.stale:
            if self.draft.reading is None and not self.draft.read_error and not self.draft.agent_error:
                await self.perform("Analyzing invoice", review.read_and_extract, self.draft, busy=self.working)
            else:
                await self.perform("Analyzing invoice", review.retry_failed_upload, self.draft,
                                   busy=self.working, accept=self.set_draft)

    async def act(self, label, function, *args, **kwargs):
        if self.draft and not self.edits and not self.stale:
            await self.perform(label, function, self.draft, *args, **kwargs)

    async def save_corrections(self):
        if self.edits and not self.stale:
            def corrected(_):
                self.edits = {}
            await self.perform("Saving and validating corrections", review.correct_review, self.draft, dict(self.edits), accept=corrected)

    async def approve(self, *, duplicate=False):
        if self.edits or self.stale or not self.draft:
            return
        def post():
            saved = self.source.load_draft(self.draft.draft_id)
            if saved.version != self.draft.draft_version or saved.status not in {"Uploaded", "PendingReview"}:
                raise DraftError("This review changed. Reload it before approval.")
            review.approve_invoice(self.draft, record_duplicate=duplicate, busy=self.working)
        await self.perform("Recording duplicate" if duplicate else "Posting approved invoice", post)

    async def save_again(self):
        def save():
            if review.save_review(self.draft) and self.draft.agent_run:
                review.catalog_checks(self.draft, self.draft.agent_run.proposal)
        await self.perform("Saving review", save)

    async def restore(self, draft_id):
        await self.perform("Restoring saved review", review.resume_review, draft_id, accept=self.set_draft)

    def confirm_quarantine(self):
        with ui.dialog() as dialog, ui.card():
            ui.label("Quarantine the complete invoice?").classes("text-lg font-bold")
            ui.label("This closes the review and moves the original to quarantine. Inventory will not change.")
            async def confirm():
                dialog.close()
                await self.act("Quarantining invoice", review.quarantine_draft, "Reviewer quarantined the complete invoice during review.")
            with ui.row():
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Quarantine invoice", on_click=confirm, color="negative")
        dialog.open()

    def render_result(self):
        result = self.draft.workflow_result
        with ui.card().classes("w-full"):
            ui.icon("check_circle" if result.status == "Processed" else "info", color="primary", size="32px")
            ui.label(result.status).classes("text-2xl font-bold")
            ui.label(result.message)
            ui.label(f"Invoice {result.invoice_id} · {result.line_count} lines")
            if result.status == "Duplicate":
                ui.label(f"Original invoice: {result.duplicate_of_invoice_id}. Inventory quantities did not change.")
            if result.status == "Quarantined":
                ui.label("Inventory quantities did not change.")
            for message in (*result.issues, *result.reconciliation_warnings):
                ui.label(message).classes("text-warning")
            if result.created_internal_skus:
                ui.label("Created internal SKUs: " + ", ".join(result.created_internal_skus))
            table(self.draft.posted_lines)
            if self.draft.posted_details_error:
                ui.label(self.draft.posted_details_error).classes("text-warning")

    async def load_saved(self):
        def load():
            return list_drafts(), list_drafts(recovery=True)
        def accept(value):
            self.saved, self.recovery = value
        await self.perform("Loading saved reviews", load, accept=accept)

    def render_saved(self):
        unsaved = bool(self.edits or (self.draft and self.draft.persistence_error))
        if self.saved:
            choice = ui.select({d.draft_id: f"{d.original_name} · {d.status} · {d.draft_id[:8]}" for d in self.saved}, label="Saved review").classes("w-full")
            self.button("Open selected review", lambda: self.restore(choice.value) if choice.value else None, enabled=not unsaved)
        if self.recovery:
            async def recover():
                def reconcile():
                    require_permission("review")
                    return [warning for draft in self.recovery for warning in reconcile_draft(draft.draft_id)]
                def accepted(warnings):
                    if warnings:
                        self.error = "\n".join(warnings)
                    else:
                        self.notice = "Recovery pass completed without repeating inventory posting."
                        self.recovery = []
                await self.perform("Recovering files and history", reconcile, accept=accepted)
            self.button("Retry file and history recovery", recover)
        self.button("Find unregistered inbox uploads", lambda: self.perform("Finding preserved uploads", unregistered_inbox_files,
                                                                           accept=lambda value: setattr(self, "orphans", value)))
        for path in self.orphans:
            async def register(path=path):
                def create():
                    return review.resume_review(create_draft(path, Path(path).name).draft_id)
                def accept(draft):
                    self.orphans = [candidate for candidate in self.orphans if candidate != path]
                    self.set_draft(draft)
                await self.perform("Registering preserved upload", create, accept=accept)
            self.button(f"Register {Path(path).name}", register, enabled=not unsaved)
