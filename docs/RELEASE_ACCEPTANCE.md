# Release acceptance

## Final integration results (2027-01-01)

**Decision: NO-GO.** The SQL and deterministic workflow acceptance below passed,
but the approved live AI run did not produce a proposal. Ammar declined another
paid call. A complete successful upload/extraction/review/posting run remains
unverified. No existing inventory database was modified and `.env` is unchanged.

| Component | Actual result |
| --- | --- |
| Python and packages | PASS: existing `tmp\phase1-venv`, CPython 3.11.8; Streamlit 1.52.2, PyMuPDF 1.28.2, pyodbc 5.1.0, OpenAI 2.54.0, Pydantic 2.14.1, python-dotenv 1.2.2, Pillow 12.3.0; direct imports and `pip check` passed. No new Python dependency. |
| OCR | Installed Tesseract 5.4.0.20240606 from the official UB-Mannheim winget package. `eng`/`osd` are present. The original Skyline scan was readable at 300 and 350 DPI; the live agent also requested its one extra reading. Description spacing and a missing OCR header word still prevent independent source corroboration of that scan. Readable OCR is not successful extraction or posting. |
| Existing SQL configuration | `localhost\SQLEXPRESS` is unavailable on this computer. The running default instance is `localhost`; no `InvoiceInventoryAssistant` database is visible there. Existing configuration/data were preserved. This is not proof about an unavailable instance elsewhere. |
| Isolated SQL | PASS: created only `InvoiceAgent_Acceptance_20270101` using Windows authentication, encrypted connection configuration and an explicit local self-signed development certificate exception. The current Windows identity has sysadmin rights; least-privilege runtime and trusted certificates remain unverified. |
| Initialization/migration | PASS after fixing nested transaction handling: initialize a fresh schema; remove only the two empty version-4 tables in this disposable database to form the inspected baseline 3; apply the real migration 004 and version marker; reconnect at version 4; rerun migrate as a no-op. No populated legacy database upgrade is claimed. |
| Schema/constraints | PASS: nine app tables, InternalSkuSequence, required index keys/filtered uniqueness, non-null supplier mapping provenance, 12 enabled/trusted FKs, 14 enabled/trusted CHECKs, and `DBCC CHECKCONSTRAINTS`. |
| Streamlit | PASS: health and root HTTP 200 on owned loopback port 8502. The pre-existing app on 8501 was left untouched. AppTest exercised upload bytes, review, catalog results, explicit choices/approval, results, inventory and history using real services. Native Firefox automation was policy-blocked; no real browser click/upload acceptance is claimed. |
| OpenAI | Key presence and configured `gpt-4o-mini` verified without exposing credentials. Exactly two authorized Responses requests ran on the Skyline fictional scan; the second requested another tool round, so the run was quarantined with no proposal or stock changes. A last-response `tool_choice=none` fix passes offline checks only. No further paid call is authorized. |
| Successful posting | PASS with explicitly labeled independent known-answer fixtures, not live model output: new-process review recovery, UI approval, three products, exact Decimal quantities/costs, two supplier mappings with provenance, posted lines, processed source file and one AgentRun. |
| Duplicates/costs | PASS: two concurrent approvals of one supplier/invoice pair produced exactly one Processed and one linked Duplicate, with one quantity increment. No extra products or duplicate lines. Purchase cost changed from 0.1000 to 0.2500 on the seeded product; its selling price remained 1.0000. Duplicate logging is the linked Invoices status record, not a required ProcessingIssues row. |
| Quarantine/rollback | PASS: unreadable bytes and an ambiguous-date UI review were quarantined with no stock changes; invalid approval was disabled. A real second-line SQL trigger rolled back provisional product/mapping creation. A second fault on existing products confirmed the exact trigger error and rolled back earlier stock writes, invoice and line changes. Temporary trigger removed. |
| Recovery | PASS: PendingReview evidence/choices restored in a new Python process without OCR/API. Ended a separate process at two genuine SQL-commit/pre-file-history boundaries; another process reconciled both twice. One matching source file and one AgentRun per invoice, no repeated stock write. Lost commit acknowledgements and arbitrary crash/concurrency combinations remain unverified. |
| Focused checks | 51 distinct offline checks passed: 19 agent, 25 validation, seven schema-command checks. Syntax and `git diff --check` passed. No full suite or ten-invoice model evaluation was run. |

Problems fixed are confined to `invoice_app/database.py` (do not nest an existing
pyodbc transaction during schema setup), `invoice_app/invoice_agent.py` (request a
proposal on the last allowed response), and `invoice_app/source_validation.py`
(approved support for existing fictional sample labels). Quantity, money, source
row coverage, totals, duplicate checks and reviewer approval remain enforced.
Unknown headers/footers, extra rows, wrong totals and OCR disagreement still block.

The initial integration harness assumed a Python `pytesseract` wrapper was needed;
the app correctly uses the Tesseract executable and no wrapper was added. AppTest
needs its upload manager and uploader state supplied explicitly because it has no
public upload setter. The duplicate check initially expected an issue row, then
was corrected to check the actual linked Duplicate invoice record. The concurrent
posting was inspected after that harness correction, not executed again. DBCC
returns no result set when no violation exists; the harness handles that case.
These harness corrections are not application fixes or hidden passing tests.

The retained isolated database contains three products at 96/40/20 units and
0.2500/1.2500/0.6000 JOD, two Processed invoices, one Duplicate and four Quarantined
invoices. All seven terminal drafts have files and one AgentRun each. SKUs are
`NEW-000003` through `NEW-000005`; deliberate rolled-back sequence consumption
explains the gaps. No acceptance trigger remains. Only fictional files were used;
local test scripts/results are retained under ignored `tmp/final_*`.

## Exact startup for this computer and isolated database

Run from the repository root in a new PowerShell terminal. These overrides leave
the existing `.env` intact and select only the retained fictional acceptance
database. They do not initialize or migrate a database. The certificate bypass is
an explicit local development exception, not a production setup. Starting the
server makes no OpenAI call; clicking extraction/retry can incur a charge.

```powershell
$env:PATH = "C:\Program Files\Tesseract-OCR;$env:PATH"
$env:SQL_SERVER = 'localhost'
$env:SQL_DATABASE = 'InvoiceAgent_Acceptance_20270101'
$env:SQL_DRIVER = 'ODBC Driver 18 for SQL Server'
$env:SQL_AUTH = 'windows'
$env:SQL_ENCRYPT = 'yes'
$env:SQL_TRUST_SERVER_CERTIFICATE = 'yes'
$env:APP_ENV = 'development'
$env:APP_DEPLOYMENT = 'local'
$env:APP_LOCAL_PERMISSIONS = 'read,review,post'
$env:RAG_ENABLED = 'false'
$env:OPENAI_MAX_MODEL_CALLS = '2'
$env:OPENAI_MAX_TOOL_ROUNDS = '1'
.\tmp\phase1-venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --server.port 8502 --server.headless true --browser.gatherUsageStats false
```

Open **http://127.0.0.1:8502**. Stop with Ctrl+C. The acceptance server started by
the integration work is stopped at handoff; the app already on 8501 is untouched.
The original digital `sample_invoices\invoice_01_northstar_office_supply.pdf`
passes independent known-answer source checks after the layout fix, but its live
extraction has not been run during this integration. Do not describe it as a
verified live AI success. The Skyline scan is still conservatively blocked by
independent OCR discrepancies. Reusing a previously processed invoice records a
duplicate rather than adding stock again.

Release still needs a separately authorized successful live AI extraction through
posting and browser acceptance. Production/shared operation also needs trusted
SQL certificates, least-privilege runtime, trusted shared identity/ingress, and
retention/backup/restore ownership. Public-RAG remains disabled. No deployment,
publication, existing inventory upgrade or new architecture phase occurred.

## Earlier stabilization preparation (historical)

The following commands were prepared, not executed, during stabilization. The
integration evidence above supersedes their previous blanket unverified status.
They remain examples for separately authorized isolated targets; do not run them
against the already initialized acceptance database or existing inventory.

## Isolated database preparation

Run PowerShell from the repository root using the existing pinned environment.
`sqlcmd` must be installed separately. The commands below use Windows authentication
and verified encrypted transport. Use a schema-administration identity for setup;
switch to the dedicated runtime identity before UI acceptance. Do not substitute
the production server or database. Stop writers and back up SQL plus invoice
folders before an eventual authorized upgrade.

```powershell
$python = (Resolve-Path '.\tmp\phase1-venv\Scripts\python.exe').Path
# If the pinned environment was created at .venv, use that path instead.
$env:SQL_SERVER = Read-Host 'Enter the approved isolated SQL Server instance'
if ([string]::IsNullOrWhiteSpace($env:SQL_SERVER)) { throw 'An isolated server is required.' }
$env:SQL_AUTH = 'windows'
$env:SQL_DRIVER = 'ODBC Driver 18 for SQL Server'
$env:SQL_ENCRYPT = 'yes'
$env:SQL_TRUST_SERVER_CERTIFICATE = 'no'
$env:APP_ENV = 'development'
$env:APP_DEPLOYMENT = 'local'
$env:APP_LOCAL_PERMISSIONS = 'read,review,post'
$env:PYTHON_DOTENV_DISABLED = '1' # Prevent fallback to the local .env target/secrets.
# Confirm the instance against the approved isolated target before continuing.
$env:SQL_SERVER
& $python -m invoice_app.database --help
```

Use **one** of the following paths. Check `$LASTEXITCODE` after each native command;
stop on any nonzero exit. A self-signed lab certificate needs an explicitly
reviewed development exception; the commands do not bypass certificate checks.

Fresh initialization (new disposable database only):

```powershell
$env:SQL_DATABASE = 'InvoiceAgent_ReleaseFresh'
sqlcmd -S $env:SQL_SERVER -d master -E -N -b -Q "IF DB_ID(N'InvoiceAgent_ReleaseFresh') IS NOT NULL THROW 50001, 'Target already exists; inspect it before proceeding.', 1; CREATE DATABASE [InvoiceAgent_ReleaseFresh];"
if ($LASTEXITCODE -ne 0) { throw 'Database provisioning failed; stop.' }
& $python -m invoice_app.database initialize
if ($LASTEXITCODE -ne 0) { throw 'Initialization failed; inspect before retrying.' }
& $python -m invoice_app.database status # Expected: Schema version 4.
& $python -m invoice_app.database migrate # Expected: version 4, no pending DDL.
```

Legacy upgrade (operator must first restore an isolated copy of the actual legacy
database as `InvoiceAgent_ReleaseUpgrade`; do not initialize that copy):

```powershell
$env:SQL_DATABASE = 'InvoiceAgent_ReleaseUpgrade'
& $python -m invoice_app.database status
sqlcmd -S $env:SQL_SERVER -d $env:SQL_DATABASE -E -N -b -Q "SELECT DB_NAME() AS TargetDatabase; EXEC sys.sp_help N'dbo.SupplierProductCodes'; SELECT OBJECT_ID(N'dbo.AgentRuns', N'U') AS AgentRuns, OBJECT_ID(N'dbo.ReviewDrafts', N'U') AS ReviewDrafts; SELECT name, is_unique, is_disabled, filter_definition FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.Invoices'); SELECT SupplierId, InvoiceNumber, COUNT_BIG(*) AS Copies FROM dbo.Invoices WHERE Status = N'Processed' AND SupplierId IS NOT NULL AND InvoiceNumber IS NOT NULL GROUP BY SupplierId, InvoiceNumber HAVING COUNT_BIG(*) > 1;"
# ONLY if inspection proves migrations 001-003 complete, 004 absent, and no marker:
& $python -m invoice_app.database migrate --baseline-version 3
if ($LASTEXITCODE -ne 0) { throw 'Upgrade failed; inspect SQL state before retrying.' }
& $python -m invoice_app.database status # Expected: Schema version 4.
& $python -m invoice_app.database migrate # Expected: version 4, no pending DDL.
```

The historical handoff does not establish the actual baseline. If inspection
proves another completed contiguous baseline, replace `3` with that inspected
integer (0-4); never guess. Baseline 4 only registers an already complete schema.
For an already versioned copy, omit `--baseline-version` entirely. Investigate
legacy mappings with missing real invoice provenance and existing processed
duplicates; never fabricate provenance or remove constraints to force an upgrade.

Migration 004 creates only `ReviewDrafts` and `IX_ReviewDrafts_Status`; it does not
rewrite inventory or invoice data. Its definition matches the fresh schema.
The runner uses a transaction-owned application lock, applies ordered pending
001-004 scripts, and commits the version marker with the DDL. Initialization
requires an empty, already provisioned database and installs version 4 directly.
`status` reports the marker only; baseline probes are not a complete drift check.
Inspect full index keys/filter, columns, foreign keys and CHECK constraints:

```powershell
sqlcmd -S $env:SQL_SERVER -d $env:SQL_DATABASE -E -N -b -Q "SELECT DB_NAME() AS TargetDatabase; SELECT Id, Version FROM dbo.SchemaVersion; EXEC sys.sp_help N'dbo.ReviewDrafts'; EXEC sys.sp_helpconstraint N'dbo.ReviewDrafts'; EXEC sys.sp_help N'dbo.SupplierProductCodes'; EXEC sys.sp_help N'dbo.Invoices'; SELECT name, filter_definition, is_unique, is_disabled FROM sys.indexes WHERE object_id = OBJECT_ID(N'dbo.Invoices'); SELECT name, is_disabled, is_not_trusted FROM sys.foreign_keys WHERE parent_object_id IN (OBJECT_ID(N'dbo.ReviewDrafts'), OBJECT_ID(N'dbo.SupplierProductCodes')); DBCC CHECKCONSTRAINTS WITH ALL_CONSTRAINTS;"
```

On a disposable copy, run two `migrate` commands from separate terminals after
the same environment setup: they must serialize and leave version 4. Repeat with
a deliberately denied DDL permission on a separate pre-upgrade copy: no partial
004 table/index or new marker/version may survive failure. Do not alter the
tracked migration files to inject a fault. Unknown/interrupted outcomes require
schema inspection before retrying. Real locking and rollback remain unverified.

## SQL and workbench acceptance

Use fictional fixtures and independent expected quantities/costs. A valid saved
digital-invoice review can be resumed without OCR or OpenAI. New extraction needs
separate authorization; do not press extraction/retry buttons for this checklist.
Use a private local workspace and disposable invoice folders, never production
originals. Copy SQL and its corresponding files together for restart/recovery.

After switching to the least-privilege runtime identity, start the UI:

```powershell
& $python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
```

Use this read-only snapshot before/after each acceptance action:

```powershell
sqlcmd -S $env:SQL_SERVER -d $env:SQL_DATABASE -E -N -b -Q "SELECT ProductId, InternalSKU, QuantityOnHand, PurchaseCost, SellingPrice FROM dbo.Products ORDER BY ProductId; SELECT InvoiceId, SupplierId, InvoiceNumber, Status, DuplicateOfInvoiceId, StoredFilePath FROM dbo.Invoices ORDER BY InvoiceId; SELECT InvoiceId, LineNumber, ProductId, Quantity, UnitPurchaseCost FROM dbo.InvoiceLines ORDER BY InvoiceId, LineNumber; SELECT DraftId, Status, Version, InvoiceId, FileReady, AgentRunId, SourcePath, TargetPath FROM dbo.ReviewDrafts ORDER BY CreatedAt; SELECT AgentRunId, InvoiceId, FinalStatus FROM dbo.AgentRuns ORDER BY AgentRunId;"
Get-ChildItem -LiteralPath '.\data\inbox', '.\data\processed', '.\data\quarantine' -File | Get-FileHash -Algorithm SHA256
```

| Gate | Manual action and required evidence |
| --- | --- |
| Duplicate prevention | Approve two independent drafts with the same supplier/invoice number concurrently. Exactly one Processed invoice and one stock increment; the other records Duplicate linked to it. A quarantined-only predecessor must not block a valid posting. Inspect the processed-only unique index and issues/history. |
| Atomic rollback | On a disposable database, deny a late transaction write (such as InvoiceLines INSERT) to the acceptance runtime identity, then approve a multi-line draft. No stock/cost, new product, mapping, invoice-line or terminal-draft partial changes may persist. SellingPrice stays unchanged. SKU sequence gaps are allowed. Restore the operator-managed grant afterward. |
| Draft concurrency | Open the same saved draft in two independent browser sessions; save different choices. A stale save/approval must conflict and require reload. Race approval against quarantine: one terminal result only. Verify version changes and no double posting. |
| Restart/resume | Save a mapped PendingReview draft, stop the server with Ctrl+C, rerun the start command, and open Saved reviews. Evidence/choices survive; no OCR/API request or inventory change occurs. Approval remains an explicit action. |
| File/history reconciliation | With an isolated debugger/fault harness, interrupt after SQL commit before file movement, after rename before FileReady, and before history commit. Restart; reload SQL outcome and retry recovery twice. One matching-hash destination, FileReady=1, one linked AgentRun, unchanged inventory after recovery. Missing/changed/conflicting files remain visible for investigation without overwrite. Simulate a lost commit acknowledgement: reload SQL before deciding outcome; never repost or infer rollback. |

No command here claims to automate concurrency or crash injection. Those are manual
acceptance actions requiring an isolated setup. Also verify runtime grants and
trusted SQL certificates. Shared identity/authorization/TLS ingress, retention,
backup/restore and storage ownership remain unresolved release gates; external
sharing stays disabled. See [PHASE4_OPERATIONS.md](PHASE4_OPERATIONS.md).
