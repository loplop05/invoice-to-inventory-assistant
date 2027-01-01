# Invoice-to-Inventory Assistant

A beginner-friendly Python/NiceGUI MVP with selectable local or SQL Server inventory storage.

V2 Phase 5 provides Workbench, Inventory, History and Settings in the normal
`python app.py` entry point. **Focused offline UI acceptance passed:** 64 tests and
browser checks with fictional invoices and disposable storage. Paid extraction,
live SQL Server and full release acceptance remain pending. The previous Streamlit
renderer/dependency remains temporarily for the Phase 7 cleanup and CLI access gate.

V2 Phase 2 implements SQLite, JSON and Excel adapters alongside SQL Server.
Implementation is **complete; verification is pending**. Invoice numbers and item
identifiers share one case-insensitive policy, confirmed on 2027-01-02. Phase 5
verified SQLite UI posting/recovery and JSON/Excel catalog reads with disposable
fixtures; full adapter/concurrency and live SQL Server acceptance remain pending.
`REFACTOR_V2.md` is the current tracker. Historical SQL acceptance below describes
the V1 implementation, not acceptance of these changes.

Extraction now uses Pydantic AI with the configured OpenAI Responses model.
Typed read-only tools and native structured output replace the custom execution
loop. Request/tool/retry limits, local OCR reservations, source checks and explicit
reviewer approval still apply. See the Phase 3 evidence and remaining acceptance
gates in [the V2 tracker](REFACTOR_V2.md).

## Current implementation

The NiceGUI app accepts English PDFs and invoice photos, saves each upload under `data/inbox`, reads selectable PDF text, and uses Tesseract OCR for scanned pages. Uploading saves a draft; **Analyze invoice** starts extraction through the configured OpenAI Responses model. The workbench shows original pages and source text beside editable invoice fields and catalog choices. Save corrections to revalidate source evidence and refresh matches; prior catalog choices are cleared. OCR, model and storage work runs outside the UI event loop. Activity shows actual recorded events and current workflow stages.

Settings verifies an existing source with read-only operations and selects it only
for the current page session. Pending open or saved reviews block switching away
from their source. Verification of the same source retains the open review.
Reopening the page returns to the environment-configured source; select an alternate
source again to restore its saved drafts. No settings, secrets or data are migrated
or rewritten by selection. Excel and JSON remain single-writer local stores.

Inventory changes require the explicit **Approve and post invoice** action. Reviewers can select an existing catalog item or explicitly request a new product for an unmatched line. Python revalidates the complete invoice and posts it atomically; duplicates are skipped and recorded, and invalid or unreadable invoices can be quarantined without stock changes. Source-backed review drafts restore evidence and product choices without another extraction; transient activity and active clients remain session-only. V1 SQL setup and migration 004 were verified against an isolated local SQL database on 2027-01-01. The `sample_invoices` folder contains ten fictional JOD invoices.

**Final integration: NO-GO.** Real SQL posting, concurrent duplicate protection,
rollback, quarantine, saved-review recovery and file/history recovery passed using
independent known-answer fixtures. The authorized two-request live scanned-invoice
extraction ended in quarantine without a proposal; Ammar declined further paid calls.
The final-response budget fix has offline checks only. A complete successful live
OpenAI extraction through posting remains unverified. See the actual results and
machine-specific startup command in [release acceptance](docs/RELEASE_ACCEPTANCE.md).

## Project structure

- `app.py` - local NiceGUI entry point; `invoice_app/ui/` contains the four views.
- `invoice_app/ui/streamlit_fallback.py` - temporary previous renderer, retained until authorized NiceGUI acceptance.
- `invoice_app/invoice_review.py` - typed active review state, reading/extraction retries, mapping choices, readiness and reviewer actions, without Streamlit rendering.
- `invoice_app/inventory_lookup.py` - read-only SQL lookups and the shared pure matching policy; posting independently reloads catalog facts under transaction locks.
- `invoice_app/` - OCR, extraction, validation, database, inventory, and posting modules.
- `docs/` - project handoff, checklist, AI scope, and startup guide.
- `evaluation/` - known answers, evaluation script, and saved reports.
- `sample_invoices/` - fictional sample PDFs and notes; scan images are in `source_images/`.
- `sql/` - SQL Server schema and migrations.
- `data/inbox`, `data/processed`, and `data/quarantine` - local invoice working folders.
- `requirements.txt` and `.env.example` - Python dependencies and portable settings.

## Run locally on Windows

Install Windows x64 CPython 3.11 and Tesseract 5.x with English `eng` data on PATH.
SQL Server and Microsoft ODBC Driver 18 are needed only for the SQL Server source.
Python packages do not install SQL Server, the ODBC driver, or Tesseract. Current
machine connectivity and OCR availability are **NOT VERIFIED**. Historical
prerequisite observations are in [development](docs/DEVELOPMENT.md).

From the repository root in PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
tesseract --version
tesseract --list-langs
```

On a new checkout, copy `.env.example` to `.env`. Keep an existing `.env` intact.
Set `OPENAI_API_KEY` outside source and retain the selected `OPENAI_MODEL=gpt-4o-mini`.
For a fresh local setup, select `INVENTORY_SOURCE=sqlite` and
`INVENTORY_PATH=data/inventory.sqlite3`. Use a private local directory; relative
paths resolve from the repository root. Initialize a **new** source explicitly:

```powershell
.\.venv\Scripts\python.exe -m invoice_app.storage.base initialize
.\.venv\Scripts\python.exe -m invoice_app.storage.base status
```

These are operator commands, not commands executed during this refactor.
Initialization refuses an existing file. App startup, inventory reads and uploads
never initialize or migrate a source. Existing installations must explicitly add
`INVENTORY_SOURCE=sqlserver` to their own `.env`; when SQL settings already exist
and no source is selected, startup stops instead of switching data. The existing
`.env` and inventory are never edited automatically. See source choices below.

Prepare the selected source, then start the single app:

```powershell
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:8080`. The listener is fixed to loopback and remote sharing
stays disabled. If the new UI needs investigation before acceptance, the retained
fallback is started explicitly with:

```powershell
.\.venv\Scripts\python.exe -m streamlit run invoice_app/ui/streamlit_fallback.py --server.address 127.0.0.1
```

Analysis and extraction retries may send invoice text to the
configured OpenAI service and incur usage costs; startup alone does not extract
an invoice. Optional Public-RAG stays disabled. Uploaded files and credentials
are ignored by Git. Keep write access to `data/inbox`, `data/processed`, and
`data/quarantine` restricted to the trusted OS account. Do not put live invoices
in a publicly shared or synced project directory; provision a private local
working copy for controlled use.

The pinned setup and offline checks are described in [development](docs/DEVELOPMENT.md).
[Refactor progress](docs/REFACTOR_PROGRESS.md) records evidence and verification limits.

## SQL Server

Select `INVENTORY_SOURCE=sqlserver`; `INVENTORY_PATH` is ignored. Install
`requirements-sqlserver.txt` instead of just `requirements.txt`. Configure
`SQL_SERVER`, `SQL_DATABASE`, `SQL_DRIVER`, and `SQL_AUTH`; SQL authentication also
needs `SQL_USER`/`SQL_PASSWORD`. Windows authentication uses the account running
Python. Keep encrypted certificate verification; self-signed bypass is for local
development only. The existing ODBC transaction/locking path is retained.

Use a separate schema-administration identity and an isolated database first.
The workbench never creates a database or applies migrations automatically.

- **New database:** provision an empty database, configure its name, then run
  `.\.venv\Scripts\python.exe -m invoice_app.database initialize`. This applies
  the current snapshot, including migrations 001–004 and schema version 4.
  Do not also run historical migrations against that fresh snapshot.
- **Existing database:** back up database and invoice folders, stop the app, and
  run `.\.venv\Scripts\python.exe -m invoice_app.database status`. For an
  unversioned database, inspect which migrations are actually installed. If
  001–003 are confirmed and 004 is absent, run
  `.\.venv\Scripts\python.exe -m invoice_app.database migrate --baseline-version 3`.
  Use the inspected version (0–4), never assume the example is correct. Once
  versioned, use `migrate` without the baseline argument. The runner checks the
  claimed baseline and applies only later scripts, in order, in one transaction.

Fresh initialization, legacy baseline-3 migration 004, version persistence and an
idempotent migration were verified in `InvoiceAgent_Acceptance_20270101` on the
local default instance. This does not upgrade any existing inventory database.
See [operations](docs/PHASE4_OPERATIONS.md)
for legacy provenance failures, required manual checks and recovery. Switch back
to a dedicated runtime identity before starting Streamlit. Runtime permissions
are SELECT/INSERT/UPDATE on the app tables and UPDATE on `InternalSkuSequence`,
without schema administration, db_owner, or sysadmin rights. Internal SKUs remain
separate from supplier codes and barcodes; processed-only uniqueness and supplier
mapping provenance constraints remain in place.

## Local inventory sources

`INVENTORY_SOURCE=sqlite|json|excel|sqlserver` selects exactly one source; there is
no automatic copying/import/export between sources. `INVENTORY_PATH` is required
for JSON and Excel and defaults to `data/inventory.sqlite3` for SQLite. Select a
private local disk path outside shared/synced folders, with Windows folder ACLs
restricted to the trusted OS user. Network shares are unsupported. Files inside
`data/` with these inventory extensions and sidecar locks are ignored by Git;
keep any custom paths outside Git too. SQLite uses Python's standard library and
requires no SQL Server/ODBC installation or `pyodbc` import.

For JSON, select `json` and a `.json` path, then use the same explicit local
initialize command. The file is one versioned state document with
`format_version`, `tables`, and a content `checksum`. Its tables are
`StoreMetadata`, `InternalSkuSequence`, `Suppliers`, `Products`, `Invoices`,
`SupplierProductCodes`, `AgentRuns`, `InvoiceLines`, `ProcessingIssues`, and
`ReviewDrafts`. `StoreMetadata` contains the source UUID/schema version/revision;
drafts additionally carry their source identity and optimistic review version.
Table rows must have exactly the schema's columns. IDs are integers, quantities
and prices are decimal **strings**, and barcodes/SKUs are strings (leading zeros
are preserved). Nulls remain null. The app validates types, unique keys, decimal
precision/ranges, statuses and foreign keys before saving the whole state.

For Excel, install `requirements-excel.txt`, select `excel` and an `.xlsx` path,
then initialize a new workbook. Each table above is one worksheet with the exact
column names/order from `invoice_app/storage/sql_store.py`; the first row is the
header. `_Format` stores `format_version` and `checksum`. **All data cells are
text**, including IDs and decimals. Each ordinary cell contains a JSON scalar
(for example text `123`, `"00123"`, `"0.2500"` or `null`); formulas/numeric cells
are rejected. `_Text` holds `Key, Part, Value` rows for JSON values exceeding
30,000 characters, referenced as `@chunk:<key>` by their table cell. Chunks start
at part `0` with no gaps. This preserves long draft/evidence snapshots without
Excel's cell-length truncation. Invoice strings are explicitly written as text
and cannot become formulas. Unknown workbook layouts are rejected; bringing in
an external workbook requires separately requested explicit column mapping.

JSON/Excel are **single-writer local sources** with a 64-MB file/200,000 total
record limit (Excel also bounds expanded ZIP data). Keep the workbook closed in
Excel and never edit inventory state by hand while using the app. A native
`filelock` sidecar serializes cooperating processes. Each operation reloads and
validates state under that lock; posting uses the same transaction-local SQLite
constraints and shared posting/matching logic as the SQLite adapter. Writes
increment the revision, validate the complete state, flush a temporary file on
the same filesystem, recheck the original digest, and atomically replace it.
Stock, duplicates, mappings, issues, drafts and run-history markers stay together;
file movement/history reconciliation remains separately retryable and idempotent.
Corrupt files, changed content checksums, lock conflicts, open workbooks, or a
failed replacement block writes. These files do not provide database multi-user
or power-loss guarantees, and a sidecar cannot coordinate arbitrary external
editors. Do not delete a lock file to bypass a running owner. Restore a backup
for external edits; no import or checksum-repair command is provided.

Pending reviews are pinned to their original source/path and persistent source
UUID (legacy SQL drafts bind on their next save). Changing source settings blocks
actions on an open review. Restore the original source and reload it; source
switching never migrates a draft or its product choices. The model/provider and
approval, duplicate, all-or-nothing stock, purchase-cost, selling-price and
provenance rules are shared across adapters. Authorize disposable-source checks
before relying on the new adapters; they have not been runtime-verified.

Implementation references: [Python sqlite3](https://docs.python.org/3.11/library/sqlite3.html),
[openpyxl](https://openpyxl.readthedocs.io/en/stable/tutorial.html), and
[filelock](https://github.com/tox-dev/filelock). No ORM or fuzzy matcher was added.

Identifier comparisons use `normalize_identifier` in `invoice_models.py`, based
only on Python's [casefold](https://docs.python.org/3.11/library/stdtypes.html#str.casefold).
Original invoice numbers, supplier SKUs, barcodes and internal SKUs stay unchanged
for display, evidence and history. Zeros, punctuation and spaces remain
significant: `00Ab-  C` matches `00aB-  c`, but differs from `0Ab-  C` or
`00Ab- C`. Supplier names retain their existing surrounding-whitespace trimming.
Python compares the original stored identifier values in every adapter, including
SQL Server, rather than relying on SQL `LOWER`, `LIKE` or database collation.
Search results are bounded; identifier/collision checks stream catalog/history
facts and may cost more on a large source. No fuzzy matching or normalized-value
rewrite is performed.

Posting scans existing internal SKUs, barcodes, supplier-scoped SKUs and
processed supplier/invoice-number pairs for normalization collisions before
writes. Inactive products participate; duplicate/quarantine history rows do not
create false processed-invoice collisions. Multiple existing records that fold
to one key block the operation and identify the conflicting records, even if
their product IDs agree. Nothing is merged or repaired automatically. Catalog
views also report collisions; JSON/Excel imports fail on conflicting constraints.
SQLite's fresh schema additionally has deterministic normalized unique indexes.
Existing SQL Server schema/indexes are retained; its transaction holds coarse
range locks while Python checks the shared keys. Existing local schemas use the
same locked Python checks without automatic schema changes. Legacy provider
constraints may reject additional value pairs; a rejection rolls back rather
than being interpreted as a duplicate or silently skipping a mapping.

## Controlled operation and optional context

`APP_DEPLOYMENT=local` and loopback binding support one trusted OS user. Review
and post permissions are checked on the server using `APP_LOCAL_PERMISSIONS`.
These settings are not per-person authentication on a shared server. Keep CORS
and XSRF protection enabled. `APP_ENV=production` requires verified encrypted SQL
transport; it does not enable shared access. Shared identity/authorization and
TLS ingress remain release blockers, and external sharing fails closed.

Leave `RAG_ENABLED=false`. If separately authorized, configure `RAG_BASE_URL`
and integer `RAG_TIMEOUT_SECONDS` (1–30). HTTP is loopback-only; remote endpoints
require HTTPS. Optional `RAG_API_KEY` sends `X-API-Key`; alternatively
`RAG_BEARER_TOKEN` sends a bearer Authorization header. Choose at most one and
store it outside source. Requests use only `/api/ask`, do not follow redirects,
and are bounded by question/response/tool limits. Responses require a nonempty
text answer, bounded string/object source/evidence lists, and an optional text
search mode. This context is untrusted and advisory; source, catalog and approval
checks still control posting. No RAG server or paid service is started by setup.

## Remaining work

- **Verified in the isolated database:** fresh initialization, migration 004, SQL
  duplicate concurrency, late posting rollback, quarantine, saved review restoration
  in a new process, and idempotent post-commit file/history recovery. See acceptance
  for the exact scope: UI actions used Streamlit AppTest, not browser automation.
- **NOT VERIFIED:** a successful complete live OpenAI extraction/posting run, real
  browser interaction, lost commit acknowledgements, runtime least-privilege grants,
  trusted SQL certificates, and a broader OCR/LLM evaluation. Public-RAG remains disabled.
- Assign retention, backup/restore and capacity policies before controlled release.
  Identifier conflicts require an authorized catalog correction outside this MVP;
  the workbench continues to block them. See [operations](docs/PHASE4_OPERATIONS.md).
