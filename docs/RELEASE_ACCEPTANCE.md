# Release acceptance after 29ff0ab

These are prepared operator commands, **not executed SQL verification**. No database
was connected or migrated during stabilization. Release remains **NO-GO** until
the applicable acceptance and operational gates pass.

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
