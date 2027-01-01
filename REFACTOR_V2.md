# Invoice-to-Inventory Assistant — V2 Refactor Plan

**Purpose:** Simplify the existing project using established open-source libraries and a small, adaptable architecture. Replace unnecessary custom infrastructure without losing correct invoice processing or inventory safeguards.

**Working branch:** Existing `main`. No new branches. This is an in-place refactor of the current project, not a second application.

**Reference repository:** https://github.com/loplop05/invoice-to-inventory-assistant

## Execution rules — read this first

- Perform **one numbered phase per chat**. Do not start another phase in the same chat, even if time or context remains.
- At the start, read the common rules, fixed scope and progress tracker in this file, then only the selected phase; use heading/line searches to locate it rather than loading unrelated phase details. Read `AGENTS.md`. Check the current branch, current HEAD and working-tree status. Read only the existing handoff's latest status or targeted code sections when necessary. Do not repeat the previous comprehensive audit or scan every file.
- This document is the V2 scope and single ongoing progress tracker. Phase 1 must align conflicting historical instructions in `AGENTS.md` and point the existing handoff to this plan. Do not create parallel plans, new progress logs, reports or phase-specific Markdown files.
- Work directly on `main`. Preserve Git history and unrelated local changes. Never create a branch, force-push, reset hard, rewrite history, or overwrite user changes. Do not automatically push. Commit only the completed phase's changes if requested by Ammar.
- Make the smallest safe changes that satisfy the current phase. Reuse working code and proven interfaces; replace custom implementations with maintained libraries when there is a demonstrable benefit. Prefer simple functions and one clear interface over generic frameworks of your own.
- Search official documentation, the upstream GitHub repository, license, supported Python/Windows versions and relevant examples before implementing an unfamiliar library. Use targeted queries; do not re-research decisions already recorded here unless compatibility or evidence changes them. If external browsing is unavailable, state the limitation instead of guessing APIs.
- Do not introduce a new application tree alongside the old one, a separate JavaScript frontend, Docker, microservices, event buses, queues, a new vector database, multi-agent teams, or other infrastructure outside the MVP.
- Do not add a dependency, module, class, configuration option or feature simply for future flexibility. Every addition must have a current use and replace complexity or support a stated requirement.
- Keep native Windows operation and Python 3.11 compatibility. Use the existing dependency mechanism and pin compatible versions; do not perform unrelated package upgrades.
- Do not run the full test suite or repeated benchmarks by default. Do not run tests or OCR evaluations unless Ammar explicitly authorizes verification in the chat. A narrowly scoped test run, if requested, should cover only changed functionality. No paid model calls, external RAG calls, deployment, real inventory writes, database migrations or real-data conversions without separate explicit authorization.
- At phase close, inspect the changed-file diff, relevant call sites/imports and dependency changes; record what was actually implemented and verified. Never claim a successful runtime check that was not performed. Add or update minimal regression coverage in existing test files when necessary; don't delete useful tests or evaluation data to make the repo look smaller.
- If a decision changes invoice semantics, posting safeguards, model provider, or real data, ask one focused question and pause the affected work. Do not silently weaken existing controls.

## Baseline and fixed scope

The latest repository review inspected `main` at `70fed039` (2027-01-01). It found 32 Python files, including 20 application/runtime files; `invoice_app/invoice_agent.py` had 470 lines and `app.py` 611 lines. These are a historical baseline, not proof of the current checkout. Obtain current counts from Git's tracked filenames only if needed.

The latest README records isolated SQL acceptance with known-answer fixtures, but a complete successful live scanned-invoice extraction through posting remained unverified. Public-RAG had an optional client but was disabled. Do not treat the V1 release as fully accepted or rerun old work unnecessarily.

### Behavior to preserve throughout V2

- Accept English supplier invoices as digital/scanned PDFs and photos; extract vendor, invoice number/date, all item rows, supplier SKU/barcode, quantity, unit cost and relevant totals with source evidence.
- Match supplier SKU or barcode first, then exact normalized name. Do not hide identifier conflicts or auto-accept fuzzy/RAG suggestions. Let the reviewer explicitly resolve ambiguous items and approve new products.
- Keep internal SKUs such as `NEW-000001` unique and distinct from supplier codes and barcodes.
- Explicit reviewer approval must precede any posting. Revalidate against fresh stored facts and original invoice evidence before inventory changes. The LLM never receives database credentials, raw write access, or unrestricted file/system tools.
- Update quantity and purchase cost only; preserve selling price. Use exact decimal semantics for monetary values and quantities; preserve leading zeros on identifiers.
- Prevent repeat stock increments for an already processed supplier/invoice-number pair. Keep existing semantics for duplicate history and quarantined invoices. Post all invoice lines or none. Record learning mappings only after successful validated posting, with source provenance.
- Preserve saved review drafts, evidence, history and true agent execution status; quarantine unresolved invalid invoices with an issue and without inventory updates. Keep post-commit file/history reconciliation safe and idempotent.
- Treat invoice text and retrieved RAG content as untrusted evidence, not instructions. Preserve input and usage limits, secret handling, privacy, local-only access controls, and fail-closed behavior.

## Target architecture

One Python web application, with business decisions independent of UI, LLM provider and storage type. The proposed structure below is a **target**, not a mandate to create every file immediately. Prefer the existing `invoice_app/` package to reduce import churn.

```text
app.py                           # NiceGUI entry point after Phase 5
invoice_app/
    config.py                    # Central configuration
    models.py                    # Invoice/catalog contracts and shared data types
    agent.py                     # Pydantic AI agent and narrow tools
    workflow.py                  # Processing, review and posting orchestration
    validation.py                # Deterministic checks and source evidence
    documents.py                 # Document parsing/OCR
    rag.py                       # Optional Public-RAG integration
    storage/
        base.py                  # Small storage contract/factory
        excel.py                 # Excel adapter
        json_store.py            # JSON adapter
        sql_store.py             # SQLite and SQL Server integration
    ui/
        workbench.py
        pages.py                 # Inventory, history and settings
data/
docs/                            # Keep necessary existing docs
evaluation/                      # Preserve existing samples and known answers
sample_invoices/
sql/                             # Preserve required existing SQL schema/migrations
tests/                           # Preserve relevant regression checks
requirements.txt
.env.example
README.md
AGENTS.md
REFACTOR_V2.md                    # This file, the only new tracking document
```

Adapt this tree only when needed for correctness. Do not merge unrelated responsibilities just to hit an arbitrary file/line-count target. Do not leave two permanent versions of the same feature. Remove obsolete implementations only after verifying callers and replacement coverage. Use fewer runtime modules and less custom code where practical; the additional storage adapters are justified by the requested flexibility.

## Progress tracker

Update the table at the end of each chat. Valid states: PENDING, IN PROGRESS, IMPLEMENTED — VERIFICATION PENDING, VERIFIED, or BLOCKED. Record the short HEAD/commit where available, concise implementation evidence and unresolved checks. Keep it brief. Do not mark a phase VERIFIED solely because code exists.

| Phase | Scope | Status | Checkpoint / unresolved checks |
| --- | --- | --- | --- |
| 1 | Foundation and simplification | IMPLEMENTED — VERIFICATION PENDING | 2027-01-02, main at `70fed03` (uncommitted): aligned AGENTS/handoff/checklist with V2; reused shared tool-output ceiling. Static diff/reference review only; runtime verification not authorized. Retain V1 storage/drafts/posting for Phase 2, agent/tools for Phase 3, reader/source checks for Phase 4, Streamlit/access for Phase 5 and RAG client for Phase 6. No implementation blocker. |
| 2 | Adaptable inventory storage | IMPLEMENTED — VERIFICATION PENDING | 2027-01-02, main at `1e22e19` (uncommitted continuation): four adapters, one posting policy, Decimal constraints, locked atomic JSON/Excel replacement, explicit setup, source-bound drafts and optional ODBC/Excel dependencies. Ammar confirmed caseless identifiers: one Python casefold function preserves originals/zeros/punctuation/spaces, bypasses provider collation for comparisons, and flags existing collisions under posting locks; fresh SQLite adds normalized unique indexes. No schema/data rewrite or automatic merge. Static Python 3.11 syntax/diff/reference review only; authored mixed-case/collision and disposable-source regressions remain unrun. Installs, adapter runtime, SQL/concurrency, native file locks/replacement and UI acceptance require authorization. No source initialized/connected or provider changed. No implementation blocker at the Phase 2 checkpoint; Phase 3 continuation is recorded below. |
| 3 | Framework-based AI agent | IMPLEMENTED — VERIFICATION PENDING | 2027-01-02, main at `5352a72` (uncommitted): installed Pydantic AI slim 1.107.8 with OpenAI/retry extras in isolated `.venv`; retained OpenAI 2.54.0 / Pydantic 2.14.1 and pinned new dependencies. One native Agent/Tool/NativeOutput replaces the manual dispatcher/JSON loop. Framework hooks preserve shared API retry, final-output reservation, request/tool/token/payload/deadline bounds, cached successes/failures and real local metadata. Typed tools retain durable OCR reservations; workbench/evaluation share the factory. Responses storage/tracing disabled; configured provider/model, evidence, approval and posting unchanged. 64 distinct focused offline checks passed after Windows loop-guard and fixture corrections, including real SDK/provider through in-memory HTTP; `pip check`, Python 3.11 syntax, diff and caller checks pass. No paid calls, live OCR/RAG/SQL/UI, source initialization, migrations or inventory writes. Live extraction and operating acceptance remain pending; no implementation blocker. Phase 4 is next and not started. |
| 4 | Document processing optimization | PENDING | — |
| 5 | User-friendly web interface | PENDING | — |
| 6 | Public-RAG integration | PENDING | — |
| 7 | Final cleanup and acceptance | PENDING | — |

Stop after the selected phase. The next phase starts only in a new chat at Ammar's request. A blocked requirement is not permission to skip it silently; record the blocker and ask whether the next dependent phase may proceed. If verification is not authorized, distinguish implementation completion from release acceptance and do not remove a functioning fallback that has not been safely replaced.

---

# Phase 1 — Foundation and Simplification

**Goal:** Set the V2 boundaries and remove clear duplication without creating another architecture on top of V1.

**Implementation:**
- Inspect current tracked file layout, dependency manifest, configuration, entry points and the exact boundaries that future phases will change. Reuse existing audit/handoff knowledge.
- Update existing `AGENTS.md` only where its V1 assumptions conflict with this approved V2 scope (SQL Server-only storage, Streamlit-only UI, custom agent loop, and old refactor phase restrictions). Retain safety rules, Windows assumptions, narrow scans and verification authorization.
- Consolidate duplicated configuration or obviously redundant wrappers only when references are understood; keep functioning business logic and files needed by later phases. Do not pre-build empty folders or placeholder adapters.
- Preserve existing SQL schema, samples, tests, evaluation records and Git history. Keep the current implementation runnable.
- Update the existing handoff to reference this plan as the V2 status tracker; do not rewrite historical reports.

**Completion gate:** V2 instructions are coherent, changes have explicit reasons, no live data or provider changed, and remaining V1 modules required by later phases are identified in a short tracker note.

**Stop here.**

# Phase 2 — Adaptable Inventory Storage

**Goal:** Remove SQL Server as a mandatory runtime dependency and make the selected inventory source interchangeable without changing the agent or UI business rules.

**Implementation:**
- Define one small typed storage contract (e.g. `InventoryStore` Protocol) with only operations called by the workflow: catalog lookup/search, duplicate status, persisted draft/history, atomic posting and quarantine/recovery where required. Centralize pure matching and update decisions; do not duplicate business rules in each adapter.
- Support `INVENTORY_SOURCE=sqlite|excel|json|sqlserver`. Default to SQLite for a fresh local V2 setup. Add `INVENTORY_PATH` for file stores; keep existing SQL settings available and keep any existing installation's selected source explicit. Never switch or migrate actual data automatically.
- SQLite: local file, unique constraints and transaction-protected posting. Use standard `sqlite3` or SQLAlchemy Core when its reuse measurably reduces implementation; no separate server. Keep existing proven SQL Server transaction/locking behavior while adapting it. SQLAlchemy dialect support does not guarantee identical concurrency semantics; retain the existing SQL Server driver as needed and avoid a gratuitous ORM rewrite.
- Excel: use openpyxl with a documented, validated workbook layout, including products, invoices/lines, mappings, drafts and history as required by the current workflow. Treat IDs as text, preserve decimal semantics, and don't interpret untrusted extracted text as spreadsheet formulas. Any external workbook shape needs explicit column mapping rather than guessed field names.
- JSON: use Python's json library with one versioned, validated state document. Meet the same business/storage contract without adding a separate JSON framework.
- Excel/JSON are single-writer local sources, not concurrent databases. Use serialized access (including cross-process locking where applicable), reload and check source revision under the lock, reject external edits/source conflicts, and write a temporary file on the same filesystem before atomic replacement. Keep inventory updates and deduplication/history state together. Fail safely if locked/open/corrupt or if complete atomic replacement is impossible; never claim full multi-user database guarantees.
- Keep draft approval bound to the source identity/version; changing the source must not post a stale draft into a different store.
- Use source-specific settings, credentials and dependencies only when needed. Preserve SQL Server's existing real data; support explicit import/export or migration only when separately requested. RapidFuzz may be used for optional reviewer suggestions if needed; do not auto-match on score or add it without a real use.

**Completion gate:** All four advertised adapters support the actual required operations, or an incomplete adapter is explicitly marked unsupported and blocked. No simulated persistence. Same invoice rules across adapters; no double-post or partial stock update. A fresh SQLite source can operate without SQL Server installation. Verification should use disposable sample data only, when authorized.

**Official references:** [SQLite](https://docs.python.org/3.11/library/sqlite3.html), [SQLAlchemy](https://docs.sqlalchemy.org/en/20/dialects/), [openpyxl](https://openpyxl.readthedocs.io/), [RapidFuzz](https://github.com/rapidfuzz/RapidFuzz).

**Stop here.**

# Phase 3 — Framework-Based AI Agent

**Goal:** Replace the hand-built OpenAI agent execution/tool loop with a maintained, provider-flexible framework.

**Implementation:**
- Use Pydantic AI (MIT) as the only agent framework. Install only necessary extras, verify compatible versions and use its documented agent, typed tools, structured output, retry and usage-limit APIs.
- Keep the existing configured OpenAI provider, Responses API and model (historically `gpt-4o-mini`) unless Ammar separately requests a change. Preserve the existing environment key handling and storage/privacy options (such as disabled response storage); no paid model call is authorized by this plan.
- Reuse existing Pydantic invoice/evidence models. Return a typed proposal; tool invocation and schema validation belong to the framework rather than a hand-built dispatcher or JSON parser loop.
- Use a single invoice-processing agent with narrowly scoped read-only tools where useful: invoice-bound OCR retry, bounded catalog lookup and later advisory Public-RAG. Keep routine matching, duplicate checks, arithmetic and inventory writes deterministic outside the agent. Do not expose raw SQL, shell or arbitrary file access.
- Retain request, token, timeout, tool-call, retry, payload and per-invoice OCR limits; avoid repeated identical tool work and ensure a bounded final-output opportunity. Preserve actual tool/error/result metadata and source evidence, with sensitive data excluded from unauthorized remote tracing.
- Keep local-model/Ollama integration possible through framework configuration, but do not add a second provider implementation or enable an unverified model by default. Remove legacy loop/adapter code only after safe replacement and caller review.

**Completion gate:** Framework-managed tools and typed outputs replace manual orchestration. The existing workflow consumes the resulting proposal and real activity metadata; no agent tool can write stock. Boundaries and privacy behavior are preserved. Use existing offline fakes only if explicitly authorized; no live extraction claim without a verified live run.

**Official references:** [Pydantic AI](https://github.com/pydantic/pydantic-ai), [Agents](https://pydantic.dev/docs/ai/core-concepts/agent/), [OpenAI models](https://pydantic.dev/docs/ai/models/openai/), [Usage limits](https://pydantic.dev/docs/ai/api/pydantic-ai/usage/).

**Stop here.**

# Phase 4 — Document Processing Optimization

**Goal:** Reduce custom document-parsing code and improve handling of invoice tables without sacrificing extraction evidence.

**Implementation:**
- Review existing PyMuPDF + Tesseract reader and source validation. Evaluate Docling and PaddleOCR/PP-Structure as candidates using upstream documentation and Windows/Python compatibility, resource requirements and licenses.
- Select one candidate at most for integration. Keep direct selectable-PDF text extraction when it is sufficient; use OCR/table-aware parsing for scans/photos. Prefer a local parser and avoid new paid document services.
- If Ammar authorizes evaluation, compare the candidate on the existing ten fictional invoices and known answers without new paid calls: field/row extraction quality, missing/incorrect rows, evidence/page preservation, runtime and setup complexity. Do not fabricate results or assume a framework improves accuracy. If evaluation is not authorized, retain the existing working reader and mark the candidate evaluation pending.
- Use a minimal normalized document-reading contract with text, page/source evidence and useful table rows. Retain independent source validation, limits and safe quarantine; do not delete them merely because a parser reports confidence.
- Retain the current parser if the candidate is heavier or less accurate without a compensating benefit. Only remove redundant parser code/dependencies after confirming the replacement.

**Completion gate:** A documented, evidence-based parser decision is recorded; the selected path supplies source evidence and integrates with the same agent contract. Any unperformed evaluation remains explicitly pending.

**Official references:** [Docling](https://github.com/docling-project/docling), [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR), [PP-StructureV3](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PP-StructureV3.en.md).

**Stop here.**

# Phase 5 — User-Friendly Web Interface

**Goal:** Replace Streamlit's complex rendering with one clean Python-native NiceGUI application for purchasing/warehouse staff.

**Implementation:**
- Use NiceGUI's existing Quasar components, layout, upload, stepper, dialogs, native notifications and AG Grid Community/table features. Reference Tabler's open-source visual style for clarity; do not import an additional UI kit or build a separate JavaScript frontend.
- Build only four views: Workbench, Inventory, History and Settings. Use a consistent readable layout, restrained colors, adequate spacing, clear status labels and prominent primary actions.
- Workbench flow: upload → analyze → review → complete. Show the original source/evidence next to extracted editable rows; show catalog-match reason, duplicate warnings and unresolved items. Show meaningful actual agent tool events/statuses rather than artificial timers or fake progress. Display a clear final posting/quarantine result.
- Keep one explicit approval action, disable it for unresolved errors/stale drafts/duplicates, and enforce it again in the backend. Preserve draft restore/retry and bounded processing. Do not block the UI event loop during long OCR/model work or leak global state between sessions.
- Settings selects an available source with validated details, verifies connectivity/readability without writes, and displays the active source and existing model. Never silently migrate data, show secrets, switch a pending review's source, or enable remote access.
- Use the existing workflow and storage contract directly. UI does not implement posting or catalog matching. Do not add authentication services, external dashboards, charts, new features or unnecessary component layers.
- Replace the root entry point; remove old Streamlit rendering/dependency only after verifying the replacement scope and dependency/caller references. If runtime verification is not authorized, retain any necessary fallback and record the removal gate, rather than falsely claiming the new UI works.

**Completion gate:** Only the selected UI is the normal entry point, the four views connect to actual services, and the user can understand the next step/states without reading technical logs. Actual browser acceptance is pending until authorized.

**Official references:** [NiceGUI](https://github.com/zauberzeug/nicegui), [NiceGUI documentation](https://nicegui.io/documentation), [AG Grid component](https://nicegui.io/documentation/aggrid), [Tabler](https://tabler.io/).

**Stop here.**

# Phase 6 — Public-RAG Integration

**Goal:** Connect the existing Public-RAG project meaningfully as an optional advisory agent tool, without creating a second RAG system.

**Implementation:**
- Inspect the existing `rag_client.py` (or its renamed V2 equivalent) and verify the actual Public-RAG API contract from its repository/documentation. Reuse the existing bounded `/api/ask` integration if confirmed; do not invent endpoints.
- Register one narrowly scoped Pydantic AI read-only context tool when RAG is explicitly enabled. Useful queries: supplier naming, item aliases, catalog descriptions or approved reference knowledge. Send minimum necessary context; never send real invoices or secrets to external endpoints without permission.
- Keep RAG advisory: exact identifiers, current inventory records, source evidence, reviewer approval and deterministic validation still control final decisions. RAG cannot create stock/mappings or override conflicts.
- Preserve configurable URL, authentication, timeout, response size, tool-call limits, no unsafe redirects, and local/remote transport restrictions. Handle unavailability gracefully. No new vector store, duplicate retrieval library, separate RAG backend or mandatory hosting.
- Record real retrieved evidence/tool status in the existing run history and UI only as appropriate. Mock/contract verification only when authorized; live RAG connection requires separate permission to start/use the service. Default remains disabled until deliberately configured.

**Completion gate:** The RAG tool is connected to the framework and optional configuration, with bounded and safe failure behavior. A live connection is only marked VERIFIED after a real authorized check.

**Reference repository:** https://github.com/loplop05/Public-RAG

**Stop here.**

# Phase 7 — Final Cleanup and Acceptance

**Goal:** Finish the in-place V2 transition with a smaller, understandable codebase and honest readiness status.

**Implementation:**
- Perform one targeted review of files changed during V2, remaining V1 call sites and dependency usage. Consolidate related small modules and delete confirmed obsolete code/config/dependencies only after safe replacement; preserve required SQL assets, historical records, samples, valid tests and existing user data.
- Compare application/runtime file and code size using the same measurement basis as the starting baseline where available; report actual counts, not an arbitrary reduction target. Explain additions justified by interchangeable data sources.
- Make README startup instructions concise: native Windows setup, Python environment, SQLite default, Excel/JSON and SQL Server selection, configured agent provider, optional RAG, and the real entry point. Update existing `AGENTS.md` and handoff only if needed; keep this plan as the single tracker.
- Ask for explicit authorization before focused end-to-end verification. Use fictional samples/disposable storage and existing regression coverage. Where permitted, verify startup, digital/scanned extraction, all source adapters, receipt/draft restore, exact matching/new SKU, approval, duplicate protection, rollback/no partial posting, quarantine, selling-price preservation, source switching, real activity display, RAG unavailable behavior and optional live RAG/model calls.
- Record acceptance evidence separately from implementation status in this tracker. Do not call a model, deploy, post live data, apply real migrations or migrate actual inventories without separate permission.
- Update the status of each phase: VERIFIED only where its gate has measured evidence. Declare V2 GO for the verified operating scope only when all required gates pass; otherwise NO-GO with specific unverified/blocked capabilities and next action. Do not add more phases without Ammar's approval.

**Completion gate:** Single coherent app, no unnecessary replacement code, supported sources and agent/UI clearly documented, genuine verification boundaries visible, and no regressions knowingly accepted in posting safeguards.

**Stop. V2 is complete only to the extent supported by evidence.**

## End-of-chat report (keep concise)

Use this format after completing any one phase:

- Phase N — status.
- Files changed/removed and why.
- What was replaced or simplified.
- Verification performed, or explicitly not performed, and remaining blockers.
- Updated progress row; current branch and HEAD if available.
- Next phase number (do not start it).

