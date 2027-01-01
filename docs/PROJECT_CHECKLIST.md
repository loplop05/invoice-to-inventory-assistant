# Project Checklist

This is the historical V1 checklist and acceptance context. [`REFACTOR_V2.md`](../REFACTOR_V2.md) is the single V2 scope and progress tracker; continue its next unfinished phase, exactly one per chat. Historical stack decisions and completed V1 phases below do not describe V2 implementation or authorize new verification. Keep their evidence intact. The tracker records Phase 5's 64 passing focused tests, authorized offline browser checks, resulting UI fixes and remaining live-provider/source/release limits. The temporary Streamlit/CLI dependency cleanup belongs to Phase 7. Phase 6 is next and has not started.

## Decisions already made

- [x] Use Python, Streamlit, SQL Server, PyMuPDF, and Tesseract.
- [x] Accept digital PDFs, scanned PDFs, and invoice photos.
- [x] Require explicit workbench approval before inventory posting; users can map uncertain rows to real catalog products or explicitly choose new-product creation. This 2026-12-14 request supersedes the earlier no-approval UI decision.
- [x] Quarantine the whole invoice and log the issue if it cannot be validated; do not change stock.
- [x] Detect duplicates by supplier plus invoice number and skip/log them.
- [x] Match by supplier SKU/barcode, then exact product name; create unmatched products with `NEW-000001` style internal SKUs.
- [x] Add invoice quantity and update purchase cost; never change selling price.
- [x] Let the agent use bounded tools; Python validation/services control database writes.
- [x] Learn supplier-specific SKU mappings only from validated invoices that post successfully; keep source provenance and do not fine-tune automatically.
- [x] Use the OpenAI Responses API with `gpt-4o-mini`.
- [x] Integrate the optional Public-RAG API as a read-only agent context tool. Configure `RAG_BASE_URL` and enable it only when the separate RAG server is running.
- [x] Generate ten fictional sample invoices: five digital PDFs and five scanned PDFs.
- [x] Quarantine numeric dates that remain ambiguous between day/month and month/day; use clearer local 300-DPI OCR for scans; classify a valid 13-digit EAN code as a barcode.
- [x] Allow one extra local OCR reading per unclear scanned page; the retry tool is bound to the uploaded file and page number.
- [x] Use source checks instead of a numeric model-confidence posting cutoff; all six wrong fields in the saved evaluation reported 0.95–1.0 confidence.
- [x] Retry a failed OpenAI extraction call once before quarantine, and allow a later valid upload after an earlier quarantined copy.

## Final integration acceptance (2027-01-01)

- [x] Verify pinned Python/dependencies/imports and `pip check`; install Tesseract with English data and read the Skyline scan. Verify OpenAI key presence/model without displaying credentials; leave Public-RAG disabled.
- [x] Inspect the actual SQL installation read-only: default `localhost` instance, configured SQLEXPRESS unavailable, no existing inventory database visible there. Preserve existing inventory and `.env`.
- [x] Create isolated `InvoiceAgent_Acceptance_20270101`; fix nested schema transaction; verify fresh setup, actual migration 004 from baseline 3, persistent version marker and no-op migrate. Verify nine tables, sequence, index keys/filters, trusted constraints and DBCC.
- [x] Start Streamlit on loopback port 8502; health/root HTTP 200. Preserve the pre-existing port-8501 app.
- [x] Run the authorized two-request scanned-invoice extraction through real upload-manager bytes and app extraction action in AppTest. It failed at the tool-round limit and quarantined safely. Record this as a failed live acceptance, not a successful extraction.
- [x] Fix the last permitted API response to request a proposal rather than another tool round; add approved narrow support for existing sample labels. Pass 51 focused offline checks (19 agent; 25 validation; 7 schema commands), syntax and diff checks. No further paid call after Ammar declined it.
- [x] Use explicitly labeled known-answer fixtures for real SQL/UI recovery, explicit approval, product creation/mapping, exact stock/cost updates, history and file movement. Never describe fixture proposals as live AI extraction.
- [x] Verify two concurrent duplicate approvals post once; verify late SQL trigger rollback, unchanged selling prices, unreadable/ambiguous-date quarantine, new-process PendingReview recovery, and twice-repeated post-commit file/history reconciliation. Remove the temporary SQL trigger.
- [x] Record actual results and exact isolated launch commands in `RELEASE_ACCEPTANCE.md`, README and handoff. Retain isolated fictional evidence; do not upgrade existing inventory.
- [ ] Obtain new approval for a small successful live extraction-to-posting acceptance. The two-request Skyline run failed; no further paid calls are authorized. OCR source discrepancies still block that scan.
- [ ] Complete browser acceptance (Windows browser policy blocked automation), trusted SQL transport/runtime permissions and inherited operational release gates. **Final decision: NO-GO.**

## Release stabilization after 29ff0ab (2027-01-01; historical)

- [x] Keep the existing UI and pinned Streamlit 1.52.2; replace unsupported tab callback/`.open` usage, remove eight dataframe `alt` arguments, and fix the directly discovered unsupported title `icon` argument without changing the visible icon.
- [x] Pass guarded offline AppTest startup/review/result smoke across three tabs and all eight dataframe sites; pass separate loopback health/root HTTP 200 startup and stop the owned server. No SQL, OCR, OpenAI or full suite.
- [x] Inspect migration 004, fresh schema and version runner; prepare exact isolated setup/upgrade commands and a concise SQL/recovery acceptance checklist in `RELEASE_ACCEPTANCE.md`. Record actual evidence in `REFACTOR_PROGRESS.md`; no database execution.
- [ ] Obtain authorization for isolated SQL initialization/upgrade and complete duplicate, rollback, draft race, restart/resume and file/history reconciliation acceptance. Resolve inherited runtime transport/grants, shared identity/ingress and retention/backup gates. **Release: NO-GO pending these checks.** No new architectural phase.

## Repository organization

- [x] Group supporting Python modules in `invoice_app/`, keep `app.py` as the root entry point, move project guides to `docs/`, and place scanned sample images in `sample_invoices/source_images/`. Update imports and root-relative paths for the new layout.

## Remaining work

### Refactor Phase 1 foundation (2027-01-01)

- [x] Record current commit, interfaces, limitations, and historical extraction-only baseline in `REFACTOR_PROGRESS.md` without repeating the audit.
- [x] Pin existing direct and transitive dependencies for Windows/Python 3.11; document Tesseract and ODBC prerequisites and ignore the local virtual environment.
- [x] Add offline regression coverage using standard-library `unittest` and one CI workflow; preserve runtime behavior, SQL files, data, and evaluation artifacts.
- [x] Record the authorized focused offline verification outcome and Phase 2 readiness in `REFACTOR_PROGRESS.md`: fresh pinned install, dependency/import checks, and all 37 tests passed once. Hosted CI and live OCR/API/SQL/UI remain unverified in Phase 1. Phase 2 can begin; it has not started.

### Refactor Phase 2 extraction and evaluation (2027-01-01)

- [x] Reproduce the repeated-tool failure offline: before the fix, 9 fake model calls and 8 repeated supplier-handler executions; after the fix, 2 calls and 1 execution, then a clear no-progress error.
- [x] Share one per-invoice extraction factory between workbench and evaluation. Preserve bounded OCR retry and deliberately enabled advisory Public-RAG; move routine SQL matching/duplicates to shared deterministic Python checks.
- [x] Add independent model/tool call caps, the existing round cap, canonical repeated-call caching/detection, actual counts, and genuine outcome/error timestamps. Reuse OCR attempts across review retries and identical SQL reads within a catalog pass.
- [x] Preserve strict raw/normalized proposals and existing approval/posting policy. Remove the superseded SQL model-tool factory, duplicate factories/wrappers/imports, and extra harness-level retry after targeted reference searches.
- [x] Separate known-answer correctness, source eligibility, observed catalog readiness, and unobserved posting in evaluation. Write new run artifacts; preserve historical reports/known answers. Rescoring makes no new OCR/API/SQL calls.
- [x] Run the authorized focused fake-client checks once: all 41 passed, no reruns. No live API/RAG/SQL/UI checks or ten-invoice OCR evaluation were run. See `REFACTOR_PROGRESS.md` for exact verification and limits.
- [x] Record Phase 2 completion and Phase 3 readiness at that milestone. Phase 3 is now complete below. Earlier checklist entries describing model-driven routine SQL tools are historical and superseded by these refactor milestones.

### Refactor Phase 3 deterministic approval and posting (2027-01-01)

- [x] Confirm Phases 1 and 2 are complete, read current boundary code, and keep inspection scoped; starting commit `01abf4f`, clean working tree.
- [x] Require one backend `InvoiceApproval` contract in workflow and posting. Missing/false approval blocks before files or SQL; reject malformed/conflicting reviewer decisions. Require explicit per-line intent for unmatched-product creation; never use model match IDs as write authority.
- [x] Retain transaction-scoped duplicate/catalog rechecks, exact identifier precedence, selected-product revalidation, all-or-nothing posting, unique internal SKUs, mapping provenance, Decimal quantities/costs, and unchanged selling price. Block conflicting or inactive identifiers and values SQL would round.
- [x] Distinguish confirmed, mismatch, and unsupported source rows; enforce one-to-one corroboration and complete multi-page coverage, printed line amounts/totals, and complete second-OCR checks. Unknown numeric layouts, headers, wrapped rows, or footers block rather than being guessed.
- [x] Remove the unused 245-line `controlled_agent_tools.py` and its private-helper imports after targeted reference searches. Migrate the actual workbench approval call and update `AI_AGENT_SCOPE.md`; retain a single posting policy.
- [x] Run authorized focused offline regressions: initial 51 passed; affected follow-up 26 passed after three new cases and barcode-write preservation, giving **54 distinct checks passed**. Final identifier/date fixes passed two existing source methods with added subcases. Include actual reviewer mapping/approval handlers with fakes, actual source-gate composition, quarantine-only writes, duplicate/rollback calls, and no inventory writes on quarantine. No full suite, OCR evaluation, paid API, live SQL, real inventory files, or live UI used.
- [x] Record Phase 3 completion, supported-layout limits, and remaining live-verification limits in handoff/progress. No known Phase 3 implementation blocker remains. Phase 4 is ready when requested and has not started; this session stops here.

### Refactor Phase 4 local protection, durable review, and staged lifecycle (2027-01-01)

- [x] Confirm Phases 1–3 complete; keep inspection scoped, starting from clean commit `275892d`.
- [x] Default to loopback/local OS trust, check effective binding, and enforce read/review/post permissions at server actions. Keep external sharing disabled because trusted shared identity is absent; document the production blocker without inventing authentication infrastructure.
- [x] Separate SQL encryption/certificate trust; verify certificates by default and enforce encrypted verified transport in production, with an explicit self-signed development option. Escape ODBC values, suppress password repr/driver details, and document dedicated runtime grants without changing a real database.
- [x] Add one minimal SQL `ReviewDrafts` migration plus matching fresh schema: stable ID/source/hash, bounded proposal/evidence/reading snapshot, mapping choices, actor, status, optimistic version, timestamps, and links to existing invoice/run records. Save before approval and restore without a paid extraction. Persist OCR-attempt reservations before execution so restart does not reset the budget.
- [x] Keep files staged until the inventory/quarantine SQL transaction links a terminal draft. Reconcile deterministic hash-checked file destinations separately; record run history and its retry marker together. Reload unknown commit outcomes instead of assuming rollback or auto-quarantining. Retain existing stock/duplicate/price/mapping rules.
- [x] Add saved-review, retry-save, terminal recovery, and bounded unregistered-inbox recovery UI. Remove the superseded move/restore/history helpers and obsolete error-result paths after reference searches; retain bounded presentation events, session clients, and catalog caches.
- [x] Add page/pixel/text/request/tool/RAG/audit ceilings; preserve upload/timeouts. Persist only necessary resume/evidence data and compact tool metadata. Explain unresolved retention/backup/capacity policy; no automatic purge.
- [x] Confirm the tracked inbox PDF matches the fictional Sunrise sample through full-page and original embedded-image pixels (byte hashes differed); untrack only that working copy using `git rm --cached`. Preserve its local file, canonical samples, Git history, old reports, and migrations. Keep working data and secret configuration ignored.
- [x] Complete authorized focused offline checks: **87 distinct checks passed** across affected runs; final affected run **44 passed**, including all 23 new Phase 4 checks. Record the initial harness/fixture failures and follow-ups in `REFACTOR_PROGRESS.md`. No full-suite run, real SQL, paid services, OCR evaluation, real invoices, or live UI.
- [x] Update handoff/progress and `PHASE4_OPERATIONS.md`. Phase 4 implementation is complete; Phase 5 may begin when requested and has not started. Stop at this milestone.
- [ ] Separately authorize and run isolated SQL migration, locking/concurrency, duplicate/rollback, unknown-commit/file/history recovery, and least-privilege verification. Migration 004 is unapplied.
- [ ] Verify trusted SQL certificate/name and live Streamlit restart/resume. Shared identity/authorization/ingress and retention/backup policy remain production gates; external sharing stays disabled.

### Refactor Phase 5 review simplification and confirmed dead-code removal (2027-01-01)

- [x] Confirm Phases 1–4 complete from progress/current boundaries; start from clean `6c5d5fc`, use the original audit context, and keep inspection scoped.
- [x] Keep `app.py` as UI/composition; move typed active review state, upload/read/extraction orchestration, retry decisions, choices, readiness and terminal actions to one Streamlit-free review module. Keep durable SQL snapshots and lifecycle authority unchanged.
- [x] Use one pure matching/choice policy for SKU, barcode, exact normalized names, conflicts, ambiguity and explicit reviewer intent; preserve independent locked catalog/duplicate/active/barcode checks in posting.
- [x] Replace mixed catalog/display-label dictionaries with small dataclasses beside existing models. Migrate extraction/evaluation consumers, merge/delete `agent_tools.py`, consolidate read/extract retries, and remove the redundant catalog-retry wrapper, unused state/imports and unreachable UI branch after reference checks. Legacy terminal action code was already removed in Phase 3.
- [x] Retain documented public/operator interfaces and all six live direct dependencies; record uncertain candidates and actual deletion reasons without touching schemas, migrations, source fixtures, historical reports, secrets or user data.
- [x] Complete authorized focused offline verification: **90 distinct checks passed**. Initial run: 89 passed, one UI-fake columns error; corrected fixture passed alone. Final two affected checks passed after removing unused view state/retry wrapper. No full suite, live SQL/API/OCR/UI or deployment.
- [x] Record before/after module/line counts, update architecture/development instructions and handoff, and stop at Phase 5. Phase 6 is ready when requested and has not started; inherited SQL/deployment/retention gates remain.

### Final Refactor Phase 6 bounded work and reproducible native setup (2027-01-01)

- [x] Confirm Phases 1–5 from progress and scoped residual paths, starting from clean `328c4a5`; keep one Python/Streamlit app without new infrastructure or provider changes.
- [x] Batch exact normalized-name fallback into one streaming catalog read per review and one lazy transaction-locked posting scan. Keep every ambiguous candidate, identifier precedence, new products visible to later lines, fresh SQL stock deltas and all final safety reads. No persistent stock cache or speculative normalization column.
- [x] Reuse fresh native text only within hash-checked source corroboration; keep independent 300/350-DPI OCR observations and the existing one-attempt model OCR retry cache. Preserve page/pixel/payload limits, the 30-second process timeout and add a cooperative document deadline. Share bounded streaming hashing with durable drafts while keeping their public hash interface.
- [x] Keep optional RAG disabled, advisory and bounded; validate URL/timeouts/response shape, support explicit API-key or bearer authentication and deny redirects. Verify with a stub only.
- [x] Add explicit initialize/status/migrate operator commands, a minimal version marker, inspected legacy baselines, transaction serialization and ordered historical migrations. Document new versus existing database paths and unresolved legacy provenance; apply nothing to real SQL.
- [x] Finalize README, dependency/configuration and operations documentation for native Windows, Python 3.11, SQL/ODBC, Tesseract, trusted local access and controlled deployment requirements. Declare existing Pillow use directly without changing its pin.
- [x] Remove replaced per-name scan loops, dead cache argument handling, duplicate hash implementation and redundant RAG validation/imports after scoped reference searches. Preserve public helpers, fixtures, migrations, evidence, constraints, local data and the independent source/posting checks; no tracked file deletion was justified.
- [x] Run one focused offline selection: 102/106 initially passed; fix four harness/contract fixtures and rerun only those four, all passed. **106 distinct passing checks**, including 19 new Phase 6 methods. Compare fake operation counts and record the starting-HEAD comparison, syntax/dependency/configuration/diff review in `REFACTOR_PROGRESS.md`; no full-suite run or live service checks.
- [x] Finish all six phase implementation records and acceptance review; no additional refactoring phase. No push, merge, publication or deployment.
- [ ] **NOT VERIFIED:** separately authorize isolated initialization/legacy migration/version marker, concurrent schema commands, constraints/provenance/uniqueness, posting/review races, rollback and unknown-commit/file/history recovery, runtime grants and certificate handling.
- [ ] **NOT VERIFIED:** actual OCR/LLM evaluation, external RAG, and complete live UI upload/review/post/duplicate/quarantine plus restart/resume. Supply trusted shared identity/authorization/ingress and assign retention/backup/restore/capacity owners before release. External sharing stays disabled.

### 1. Prepare the development environment

<!-- Refactor milestones above take precedence over historical implementation notes below. -->

- [x] Install or verify Python and the project dependencies on the development computer. Verified Python 3.11.9, Streamlit 1.68.0, and PyMuPDF 2.2; the global environment has an unrelated `rag`/`pypdf` version warning from `pip check`.
- [x] Install or verify Tesseract and English language data. Verified Tesseract 5.5.3.20260724 on PATH with `eng` and `osd` language data available.
- [x] Run the current upload/OCR prototype with a sample invoice and record any setup problems. Streamlit served HTTP 200; digital text extraction and scanned Tesseract OCR both succeeded with no unreadable pages. The in-app browser permission gate declined the local URL, so the upload widget itself was not exercised.

### 2. Connect SQL Server

- [x] Confirm SQL Server instance and authentication method when database work begins. Configured local SQL Server Express `localhost\SQLEXPRESS` with Windows authentication.
- [x] Create the `InvoiceInventoryAssistant` database and apply `sql/schema.sql`. Verified all six expected tables.
- [x] Store connection settings in environment variables or a local `.env` file; keep secrets out of Git. Local settings are in ignored `.env`; portable defaults are documented in `.env.example`.
- [x] Add a small Python database connection module and verify safe read queries. Implemented in `invoice_app/database.py` with `pyodbc`.

### 3. Extract and evaluate invoice data

- [x] Define the structured invoice data format, including evidence and page numbers. Implemented in `invoice_app/invoice_models.py` with strict Pydantic models.
- [x] Extract supplier, invoice number/date, item description, supplier SKU/barcode, quantity, and unit purchase cost. The OpenAI extraction path is connected to the app and returned complete proposals for one digital and one scanned sample.
- [x] Use `Decimal` for all money and quantity calculations where appropriate. The agent validator parses quantity and unit cost strings with `Decimal`.
- [x] Integrate the optional Public-RAG API before evaluation work. The client and bounded `retrieve_supplier_context` tool are implemented in `invoice_app/rag_client.py`; the local service is not running yet.
- [x] Create a known-answer data file for the ten sample invoices. `evaluation/known_answers.json` records the headers, totals, and 33 item rows checked against the sample PDFs; every line sum matches its subtotal.
- [x] Compare OCR/extraction results with those known answers and record accuracy by field. The initial run found 212/225 fields and 2/10 complete invoices correct, with eight wrong proposals passing field validation. RAG was disabled.
- [x] Resolve the sample-revealed extraction and posting-safety gaps: blank optional codes, valid EAN-13 barcode classification, ambiguous numeric dates, and OCR-damaged identifiers/names. `invoice_app/source_validation.py` now checks the original file and a second OCR pass before `post_invoice` connects to SQL. The latest extraction-only run found 219/225 fields and 6/10 complete invoices correct; all four incorrect proposals were blocked, five correct invoices were eligible, and one correct invoice was blocked by its ambiguous printed date. This ten-sample result does not establish safety on real invoices.

### 4. Implement inventory rules and safe tools

- [x] Add supplier and product lookup functions for exact barcode, supplier SKU, and exact normalized name. Implemented as parameterized read-only services in `invoice_app/inventory_lookup.py`.
- [x] Add duplicate detection using supplier plus invoice number. `invoice_app/inventory_lookup.py` now performs a parameterized read check, returns the existing invoice metadata, and supports excluding the current invoice row; transaction-level duplicate protection remains part of atomic posting.
- [x] Add deterministic validation for required fields, quantities, costs, duplicates, and invoice totals when present. `invoice_app/invoice_models.py` now validates these independently of model confidence, including line/subtotal and subtotal-plus-tax checks within one cent when the relevant totals are present.
- [x] Generate unique internal SKUs for new products. `invoice_app/inventory_service.py` consumes the SQL Server `dbo.InternalSkuSequence`; `invoice_app/invoice_posting.py` calls it before inserting unmatched products.
- [x] Add atomic invoice posting in one SQL transaction; rollback everything if a required line fails. Implemented in `invoice_app/invoice_posting.py` and called by the Streamlit workflow; direct model-callable action tooling remains pending.
- [x] Update quantity and purchase cost only; never update selling price. The posting `UPDATE` changes only `QuantityOnHand` and `PurchaseCost`.
- [x] Save learned supplier SKU mappings only after a successful validated post, with source invoice provenance. The posting transaction writes `SourceInvoiceId`, and rollback removes the mapping if any later line fails.
- [x] Historical milestone: expose narrow read-only lookup tools. Phases 2 and 5 supersede that registration: deterministic `inventory_lookup.py` performs routine supplier/product/duplicate checks; extraction registers only OCR retry and deliberately enabled advisory context. No raw SQL or credentials reach the model.
- [x] Historical milestone: expose deterministic validation, posting, and quarantine as controlled agent tools. Local mocked action checks and a no-upload Streamlit page load passed at that time. Phase 3 removed the unused `controlled_agent_tools.py` path; the reviewer now passes explicit approval directly to the deterministic workflow/posting boundary.

### 5. Add the cloud AI agent

- [x] Choose the cloud AI provider and model. OpenAI Responses API with `gpt-4o-mini` selected on 2026-12-13 and configured through `OPENAI_MODEL`.
- [x] Add the API key securely outside source code and Git. The local ignored `.env` contains the key; its value was not read or exposed.
- [x] Make the agent return structured fields with evidence and confidence values. Implemented with strict Pydantic Structured Outputs.
- [x] Historical action-tool milestone, superseded by Phases 2–5: let it use OCR/lookup/action tools. The app registers `read_invoice_text` for scanned-page retry with the existing read-only inventory tools, and the bounded post-extraction action call offers validation, posting, and quarantine. The model cannot select a file path or SQL. A local mocked retry check passed; the complete paid tool sequence has not been runtime-verified.
- [x] Treat invoice text as untrusted input and ignore instructions embedded in it. The OpenAI instructions explicitly limit the model to extraction and registered tools.
- [x] Set the confidence rule and maximum OCR retries using measured sample results. Ammar chose no numeric confidence cutoff because a 0.95 cutoff would miss all six wrong saved fields and block 36 correct fields. `invoice_app/document_tools.py` allows one extra OCR reading per unclear scanned page; source checks and deterministic rules gate posting.

### 6. Add unattended quarantine and evaluation

- [x] Move unresolved invoices into `data/quarantine` and save issue details in SQL Server. Implemented in `invoice_app/invoice_quarantine.py` and called by the automatic workflow.
- [x] Ensure quarantine never changes inventory. The service only writes invoice/issue records and restores both file/database state on failure; the workbench can explicitly quarantine a reviewed invoice, while unreadable/extraction failures retain automatic quarantine.
- [x] Record agent output, evidence, tool results, validation, and final status for each run. `invoice_app/agent_run_history.py` persists these fields in `dbo.AgentRuns`, and the automatic workflow records terminal outcomes.
- [x] Evaluate against the known-answer samples and independent checks; do not count the agent's confidence alone as proof. The report compares source-checked fields, OCR phrase visibility, line counts, and deterministic validation outcomes; wrong values sometimes carried 0.9–1.0 confidence.
- [x] Add safe retry and duplicate protection so an invoice cannot post twice. `invoice_app/invoice_agent.py` disables hidden SDK retries and performs at most one explicit retry for a failed extraction call. Both lookup and posting treat only `Processed` invoices as duplicate blockers, so a quarantined copy can be reuploaded. `sql/migrations/003_processed_invoice_uniqueness.sql` was applied locally and adds a unique filtered index on processed supplier/invoice pairs; the fresh schema includes it too. A mocked retry check and read-only duplicate/index checks passed. Concurrent end-to-end posting is not yet runtime-verified.

### 7. Finish the Streamlit experience

- [x] Show processing status, successful posting results, duplicate skips, and quarantine reasons from workflow/SQL responses.
- [x] Add a simple inventory view and invoice history. `invoice_app/inventory_views.py` provides read-only SQL queries for up to 200 active products, 200 recent invoices, and one invoice's lines/issues. `app.py` shows Inventory and Invoice history tabs with a selectable history row; hidden tabs do not query the database on each rerun. Local SQL reads returned three products and one history row, and the running Streamlit agent API loaded both tabs without an exception. Dataframe-row selection itself was not exercised by the headless API.
- [x] Redesign the invoice screen as an Invoice Agent Workbench. It keeps upload, extraction, and source text; adds per-line evidence, SQL-backed match status, bounded catalog search, explicit product/new-product choices, actionable validation retry, activity lifecycle entries, and an explicit approve-and-post action. Approval uses the atomic posting workflow and the result reads committed line details from SQL.
- [x] Keep approval from being automatic or duplicated in the Streamlit request. The UI disables approval while posting and after a terminal result; the server action handler also rejects a second in-progress or terminal request, and SQL retains its transaction-level duplicate guard.
- [x] Keep the activity timeline truthful. The UI shows captured upload/read/API/tool/SQL/workflow/reviewer events with UTC timestamps and real results/errors. The backend has no dedicated activity-feed endpoint and draft/reviewer events are session-only.

### 8. Verify the complete MVP

- [x] Verify successful invoice posting, duplicate skipping, new product creation, and internal SKU generation. In a fresh temporary SQL Server database, the first fictional invoice posted three lines, created `NEW-000001` through `NEW-000003`, and saved two supplier-code mappings. A second copy was recorded as `Duplicate` pointing to the first invoice; products, quantities, and costs were unchanged. The temporary database and test file copies were removed.
- [x] Verify that an unreadable or invalid invoice is quarantined with zero stock changes. In an isolated SQL database, an ambiguous-date sample and an unreadable PDF were both moved to `data/quarantine` with issue records; the database had zero products and zero invoice lines. The unreadable-file check exposed a Windows file lock from failed path-based PyMuPDF opening, so `invoice_app/document_reader.py` now opens file bytes. Digital and scanned reading still worked, and temporary data was removed.
- [x] Verify that a database failure rolls back the whole invoice transaction. In a fresh temporary SQL database, a trigger forced failure while inserting the second invoice line. The workflow quarantined the original and logged an issue; suppliers, products, supplier-code mappings, and invoice lines all remained at zero. The temporary database and copied file were removed.
- [x] Verify that purchase cost changes while selling price remains unchanged. In an isolated SQL database, an existing product with quantity 5, purchase cost 0.1000 JOD, and selling price 1.0000 JOD matched an invoice line by exact name. After posting, quantity was 53 and purchase cost was 0.2500 JOD; selling price was still 1.0000 JOD. The temporary database and copied file were removed.
- [x] Verify OCR and extraction on all ten sample PDFs. All pages were readable; one API extraction error succeeded on a single retry. The recorded accuracy is below safe unattended posting quality, so this is a completed evaluation, not a passed end-to-end MVP check.
- [ ] Run the checks when Ammar asks for live implementation verification. A prior live Streamlit upload using the fictional sample exceeded the extraction tool-call limit and was quarantined; the isolated database was removed. Phase 2 now fixes the repeated loop and extraction composition with passing fake-client checks only. No live retry was run; do not mark the live path verified.

## Current gaps

All six refactor phases are implemented. Final integration verified migration 004 and the version marker only in `InvoiceAgent_Acceptance_20270101`, plus real SQL posting/duplicates/rollback/quarantine and cross-process draft/file/history recovery with known-answer fixtures. The live two-request Skyline extraction failed safely; no further paid calls are authorized. A successful live extraction-to-posting run, actual browser interaction, least-privilege runtime/trusted transport and the inherited operational gates remain unverified. See the final integration section above and `RELEASE_ACCEPTANCE.md`; older unchecked SQL milestones and action-tool/session-only notes are historical.

The workbench requires explicit approval before inventory posting. Catalog choices are saved durably and rechecked in the posting transaction; products are created only for explicit reviewer intent. Saved reviews restore without another extraction, and terminal SQL outcomes control file/history recovery. Session state holds presentation and transient activity, not lifecycle authority. There is no separate activity-feed service. Real service/UI actions passed under Streamlit AppTest, with no browser acceptance claim. Release remains NO-GO.
