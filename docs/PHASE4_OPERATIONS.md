# Local review storage and recovery

The V2 normal entry point is `python app.py` (NiceGUI, loopback port 8080).
Runtime/browser acceptance is pending in `REFACTOR_V2.md`. The retained fallback
starts with `streamlit run invoice_app/ui/streamlit_fallback.py`; its tracked
`.streamlit/config.toml` binds to `127.0.0.1` and preserves CORS/XSRF protection.
Both UIs limit uploads to 25 MB. Runtime checks inspect the selected UI's effective
listener, so a non-loopback address fails closed. Local access
trusts the OS user and local machine. Do not expose it through a tunnel or reverse
proxy: this is not an authenticated shared deployment.

`APP_DEPLOYMENT=local` is the only supported deployment. Other values are blocked.
`APP_LOCAL_PERMISSIONS=read,review,post` grants the local operator all actions;
`read,review` allows review and quarantine without posting, and `read` allows
viewing only. Posting requires read, review, and post. Permissions are read on
the server at action time; UI state, invoice/model text, HTTP headers, and
reviewer-supplied actor IDs do not grant permission. This is a small local
capability boundary, not a multi-user identity or role-management system.

No trusted shared identity configuration was found in the inspected app/config:
no project/user Streamlit secrets file and no recognized identity-provider
environment names were present (values were not inspected). Shared deployment
remains blocked until an operator supplies trusted authentication, validated
identity-to-review/post authorization, TLS/ingress configuration, and verifies
the integration. No custom passwords, proxy-header authentication, or identity
provider were invented. Production use also needs credential and retention review.

## SQL setup, performed separately

**Migration 004 has not been applied to any database.** Phase 6 adds an explicit
operator command and one `SchemaVersion` marker; it does not change the durable
draft contract. Use a separate schema-administration identity. No automatic
migration or database creation occurs in the workbench. New command behavior
against SQL Server is **NOT VERIFIED**.

From the repository root, after configuring an isolated target in the environment:

```powershell
# Fresh, empty database provisioned by its operator:
.\.venv\Scripts\python.exe -m invoice_app.database initialize
# Inspect an existing target without changing it:
.\.venv\Scripts\python.exe -m invoice_app.database status
# ONLY when 001–003 are independently confirmed and 004 is absent:
.\.venv\Scripts\python.exe -m invoice_app.database migrate --baseline-version 3
# Later runs on an already versioned database:
.\.venv\Scripts\python.exe -m invoice_app.database migrate
```

These are separate paths: never initialize an existing database or apply old
migrations after the fresh snapshot. Initialization rejects existing user tables
or sequences. `initialize` applies `sql/schema.sql`, which already contains
migrations 001–004 and version 4. For an unversioned installation, independently
inspect the actual objects and choose the completed baseline, 0–4. A historical
handoff claim alone is insufficient. Baseline 4 records an already inspected
current schema without recreating `ReviewDrafts`.

The migration command rejects inconsistent/unsupported versions, obtains a
transaction-owned SQL application lock, and applies only later scripts, in order:
001 supplier mapping provenance; 002 agent run history; 003 processed-invoice
uniqueness; 004 durable reviews. The version marker and DDL commit together.
An exception exits the transaction without a success marker. The marker records
installation progress, not a complete schema-drift proof; inspect actual foreign
keys, unique-index keys/filter, CHECK constraints, draft columns and indexes in
the isolated acceptance run. No historical migration is edited or deleted.

Stop app writers and back up SQL plus original invoice folders first. Old
supplier mappings without trustworthy `SourceInvoiceId` cannot safely be
backfilled automatically: migration 001 may fail on populated legacy tables.
An operator must establish real provenance or stop the upgrade; never invent
invoice IDs or relax NOT NULL/foreign-key constraints. Likewise, existing
processed duplicates must be investigated before migration 003; never remove
the unique index to force an upgrade. After an interrupted/unknown setup result,
inspect `status` and the actual schema before retrying. A completed versioned
installation is a no-op on repeat. Do not drop tables, restore older application
code over a changed schema, or reverse migrations as an automatic recovery step.

Before release, separately authorize isolated initialization and upgrades from
the actual legacy baseline, repeat/no-op behavior, DDL failure rollback and
concurrent operator execution. Verify processed-only uniqueness and mapping
provenance, then all posting/review race and recovery checks below. Switch to
the least-privilege runtime identity before starting Streamlit; only the operator
setup commands require version-table writes or schema-lock/DDL privileges.

`SQL_ENCRYPT=yes` and `SQL_TRUST_SERVER_CERTIFICATE=no` are independent safe
defaults. Production (`APP_ENV=production`) rejects disabled encryption and
certificate bypass, including explicit `DatabaseSettings` objects. Configure a
trusted SQL certificate whose name matches `SQL_SERVER`. Local development can
explicitly set `SQL_TRUST_SERVER_CERTIFICATE=yes` for its self-signed server while
keeping encryption enabled. Invalid boolean/environment values are rejected.

The app uses the configured Windows identity or `SQL_USER`/`SQL_PASSWORD`; it
does not fall back to another, more privileged login. Provision a dedicated
runtime identity with only needed SELECT/INSERT/UPDATE permissions on existing
app tables and `ReviewDrafts`, plus UPDATE on `InternalSkuSequence`. It needs no
DELETE, database-creation, schema-alteration, sysadmin, or db_owner rights.
Actual grants and SQL certificate validity remain unverified; no real SQL
connection or credential inspection was performed. Connection errors suppress
driver details, passwords are excluded from settings representations, and ODBC
values are escaped. Never log a connection string.

## Durable review contract

`dbo.ReviewDrafts` is the Phase 4 lifecycle table (Phase 6 also adds the installation
version marker). Each saved upload has a UUID, canonical
inbox path, SHA-256, safe original name, versioned JSON snapshot, last actor,
status, version, and creation/update times. The snapshot contains bounded source
reading, normalized/raw proposals with evidence, response ID/model, validation
issues, usage counts, compact tool outcome metadata, selected product IDs,
explicit new-product line numbers, and consumed agent OCR page attempts.
Full tool arguments/results, duplicate UI activity feeds, SDK clients, and
catalog search caches are not persisted.

The upload is registered before reading or extraction. Reading is saved before
paid extraction; a returned proposal is saved before catalog review. Every
mapping change is saved with an expected version. A conflict, changed source hash,
or unavailable SQL storage blocks approval. Unsaved in-memory work stays visible
with a retry-save action. Use **Saved reviews and recovery → Open saved review**
after restarting. Restore loads the proposal/evidence/choices, refreshes catalog
reads, and does not invoke OCR or OpenAI. Approval is never saved or restored as
permission to post; the reviewer must explicitly approve again.

One agent OCR retry per page is reserved in SQL before executing it, including
failed attempts. Restarting or retrying extraction cannot reset that allowance.
The live per-invoice tool cache still reuses genuine outcomes within a session.
If the process stops after a provider response but before the SQL snapshot is
saved, that unsaved response cannot be recovered atomically from the provider.
An Uploaded draft never automatically triggers another paid extraction: a new
extraction requires the local reviewer action. Saved PendingReview proposals
resume without another extraction.

## Staged terminal lifecycle

1. Keep the original in inbox during validation and posting/quarantine SQL work.
2. Under the draft's SQL update/range lock, recheck version, source hash, saved
   proposal, and reviewer choices. Posting retains all catalog/duplicate/source
   and Decimal checks. The full inventory transaction also links the invoice and
   records the draft's terminal status and deterministic destination path.
3. After commit, separately reconcile the file to processed or quarantine.
   Existing matching destination with no source means the rename already
   succeeded. Missing/changed files or conflicting copies remain for investigation;
   the app does not delete or overwrite them.
4. Separately insert `AgentRuns` history and set the draft's `AgentRunId` in one
   SQL transaction under the same row lock. A retry with that marker skips another
   insert. File and history phases can finish independently.

SQL is the outcome authority. A filesystem rename and SQL commit are **not** one
atomic operation. A crash before SQL commit leaves an inbox draft; a crash after
commit leaves terminal SQL state with recoverable file/history work. A crash
after rename but before its SQL flag is repaired by checking the destination hash.
An unknown/lost commit response is not treated as proof of rollback and does not
automatically quarantine or move the file. Use **Reload saved SQL outcome** or
**Retry file and history recovery**. These actions never repost stock. A saved
terminal draft cannot be edited or posted again. Supplier/invoice duplicate
protection and the existing filtered unique index remain unchanged.

Recovery lists at most 100 terminal drafts with incomplete work per pass. Use
**Find unregistered inbox uploads** for interruption between the file write and
draft insertion (at most 100 directory entries inspected per pass); registration
preserves the original and does not extract or post it. Legacy files already in
processed/quarantine and historical invoice/run records are not automatically
rewritten. Any pre-Phase-4 inconsistency needs operator investigation; do not
infer that a historical file move proves a SQL posting succeeded.

The lower posting/quarantine services now require a durable draft ID, and lock
and finalize it inside their transaction. The workflow supplies it and performs
reconciliation. Bypassing the workflow does not bypass draft or permission checks;
a lower-service result records the planned SQL path until reconciliation finishes.

## Limits and retention

Hard ceilings: 25 MB input; 20 pages; 450 DPI; 40 million pixels per rendered
page/photo/embedded image; 200 million rendered pixels and unique embedded-image
pixels per document; 200 image references; 30,000 text characters per page;
100,000 per invoice; 500,000 serialized conversation characters; 4,000 tool
argument characters; 20,000 tool-result characters. Oversized required invoice
data is rejected, not silently truncated and approved. Existing model/tool caps
remain (10 requests, 16 tool requests, 8 rounds), with hard upper bounds; output
defaults to 2,200 tokens and cannot exceed 8,000. OCR retains 30 seconds per page;
SQL connection timeout remains 10 seconds. Optional RAG retains its configured
timeout, rejects disabled use, limits questions to 2,000 characters, reads at most
128,001 bytes to enforce a 128,000-byte response limit, and accepts at most 20
sources/evidence items and 20,000 serialized context characters. OCR stdout is
file-backed and read with a byte ceiling. These application limits do not turn
native document decoding into an isolated parser sandbox.

Draft JSON is limited to 1 MB UTF-8 (SQL also caps its NVARCHAR storage). UI events
are session presentation only, capped at 100; catalog/search caches are rebuilt.
Persist only proposals/evidence/reading needed to resume and independently check
posting, mapping decisions, terminal issues, compact tool metadata, and existing
invoice/run history. No automatic deletion was added. A business owner still
needs to decide retention periods, deletion/archival approval, backup/restore,
access to originals, and storage monitoring. Until then, retained drafts,
terminal snapshots, source files, and historical reports are preserved; there is
no claim of a completed production retention policy.
