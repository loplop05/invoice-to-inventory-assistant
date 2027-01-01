# Invoice-to-Inventory Assistant

A beginner-friendly MVP project using Python, Streamlit, and SQL Server.

## Current implementation

The Streamlit app accepts English PDFs and invoice photos, saves each upload under `data/inbox`, reads selectable PDF text, and uses Tesseract OCR for scanned pages. The OpenAI Responses API extracts invoice fields with source evidence. The Invoice Agent Workbench shows invoice details and source text beside the line review, performs read-only SQL catalog and duplicate lookups, and lets the reviewer resolve uncertain matches.

Inventory changes require the explicit **Approve and post invoice** action. Reviewers can select an existing catalog item or explicitly request a new product for an unmatched line. Python revalidates the complete invoice and posts it atomically; duplicates are skipped and recorded, and invalid or unreadable invoices can be quarantined without stock changes. SQL-backed review drafts restore evidence and product choices without another extraction; transient activity and active clients remain session-only. Fresh setup and migration 004 were verified against an isolated local SQL database on 2027-01-01. The `sample_invoices` folder contains ten fictional JOD invoices.

**Final integration: NO-GO.** Real SQL posting, concurrent duplicate protection,
rollback, quarantine, saved-review recovery and file/history recovery passed using
independent known-answer fixtures. The authorized two-request live scanned-invoice
extraction ended in quarantine without a proposal; Ammar declined further paid calls.
The final-response budget fix has offline checks only. A complete successful live
OpenAI extraction through posting remains unverified. See the actual results and
machine-specific startup command in [release acceptance](docs/RELEASE_ACCEPTANCE.md).

## Project structure

- `app.py` - Streamlit entry point and workbench.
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

Install Windows x64 CPython 3.11, SQL Server (Express is sufficient), Microsoft
ODBC Driver 18 for SQL Server, and Tesseract 5.x with English `eng` data on PATH.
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
.\.venv\Scripts\python.exe -c "import pyodbc; print(pyodbc.drivers())"
```

On a new checkout, copy `.env.example` to `.env`. Keep an existing `.env` intact.
Set `OPENAI_API_KEY` outside source and retain the selected `OPENAI_MODEL=gpt-4o-mini`.
Set `SQL_SERVER`, `SQL_DATABASE`, `SQL_DRIVER`, and `SQL_AUTH` for this computer;
SQL authentication also requires `SQL_USER` and `SQL_PASSWORD`. Windows
authentication uses the Windows account running Python. Keep SQL encrypted with
certificate verification; an explicit self-signed bypass is for development only.

Prepare the database using the sequence below, then start the single app:

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

Open the printed loopback URL. Upload/extraction may send invoice text to the
configured OpenAI service and incur usage costs; startup alone does not extract
an invoice. Optional Public-RAG stays disabled. Uploaded files and credentials
are ignored by Git. Keep write access to `data/inbox`, `data/processed`, and
`data/quarantine` restricted to the trusted OS account. Do not put live invoices
in a publicly shared or synced project directory; provision a private local
working copy for controlled use.

The pinned setup and offline checks are described in [development](docs/DEVELOPMENT.md).
[Refactor progress](docs/REFACTOR_PROGRESS.md) records evidence and verification limits.

## SQL Server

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
