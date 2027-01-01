# Refactor progress

## Phase 1 — complete (2027-01-01)

Starting commit: `f9cc6dfb60ba5bf2214e99f4cec783e8f7adcbc5`
(`Organize project files into folders`). The initial working tree was clean.
HEAD was inspected and matched the supplied audit reference `f9cc6df`; there
were no intervening committed or working-tree changes. No fresh audit was run.

### Existing interfaces protected

| Boundary | Current interface / contract |
| --- | --- |
| UI | `app.py` Streamlit entry point; reviewer approval controls posting; drafts and reviewer events are session-only. |
| Reading | `read_invoice(path, *, ocr_dpi=300, ocr_psm=4)` returns `InvoiceReading`; `read_invoice_page` supports bounded page retry. |
| Extraction | `OpenAIInvoiceAgent.extract(text)` / `extract_file(path)` return `AgentRun`; `AgentSettings` uses `OPENAI_MODEL`; Responses API, one shared explicit failure retry, SDK retries disabled. |
| Validation | Pydantic `InvoiceProposal` with evidence; `normalize_invoice_codes`, `validate_invoice_proposal`, `validate_source_reading`, and `validate_source_file`. |
| Lookup | `inventory_lookup` exact supplier/SKU/barcode/name queries and `check_duplicate`; only `Processed` invoices block reuploads. |
| Approval workflow | `process_extracted_invoice(..., agent_run=..., selected_products=..., create_new_line_numbers=...)` returns terminal `WorkflowResult`; quarantine remains separate. |
| Posting | `post_invoice(...)` revalidates before SQL, rechecks duplicates/catalog choices, then commits invoice, all lines, stock/cost, and mapping provenance together or rolls back. Selling price is untouched. |

The workbench passes explicit new-product choices. For compatibility, the lower
posting service still retains its older `create_new_line_numbers=None` behavior,
which permits creating unmatched products. Phase 1 records/tests that contract
without changing it. Supplier mappings remain in the posting transaction with
`SourceInvoiceId`; internal SKU generation still checks sequence candidates.

### Historical evaluation baseline — not newly verified

Saved artifacts: `evaluation/known_answers.json`, `evaluation/latest_report.md`,
and `evaluation/latest_results.json`. The report timestamp is
`2026-12-13T12:36:37.739513+00:00`, using `gpt-4o-mini`, RAG disabled, and read-only
tools. **219/225 fields**, **6/10 complete invoices**, and **4/4 incorrect proposals
blocked by source checks** are historical **extraction-only** results. Five correct
invoices were eligible and one correct invoice was blocked by its ambiguous date.
No inventory writes were part of that evaluation. These figures are neither
Phase 1 test results nor proof of safety on real invoices. Artifacts were preserved.

### Changes completed

- `requirements.txt`: exact pins for the six existing direct dependencies;
  `constraints.txt`: their Windows/Python 3.11 transitive snapshot. Versions came
  from current installed metadata, except compatible Pillow 12.3.0, confirmed
  available through pip. The global Pillow 13.0.0 conflicts with Streamlit's `<13`
  constraint. The isolated environment leaves the global installation unchanged.
- `tests/__init__.py`, `tests/helpers.py`, `tests/test_validation.py`,
  `tests/test_agent.py`, `tests/test_posting.py`: 37 standard-library unittest
  checks for field/source validation, fake model failures/retries/tool limits,
  duplicate/mapping choices, SKU generation, and transaction calls. Guards prevent
  accidental network, database, model, document, or OCR work.
- `.github/workflows/offline-checks.yml`: one Windows/Python 3.11.8 job installs
  the pinned packages, checks dependencies/imports, and runs the same offline suite.
- `.gitignore`: ignore `.venv/`; `README.md` and `docs/DEVELOPMENT.md`: reproducible
  setup, prerequisites, commands, and verification boundaries. Handoff/checklist
  record only this milestone; live workbench verification remains unchecked.
- Dead code/dependencies removed: **none**. All existing dependencies were retained;
  no runtime files needed editing and no unproven removal was made.

### Verification and remaining limits

Completed locally in a fresh ignored `tmp/phase1-venv`, Python 3.11.8 / Windows x64:

| Check | Outcome |
| --- | --- |
| `python -m pip install -r requirements.txt` | Successful fresh install; global environment unchanged. |
| `python -m pip check` | Passed: no broken requirements. |
| Import Streamlit, PyMuPDF, OpenAI, Pydantic, dotenv, pyodbc | All six imported successfully; versions match direct pins; Pillow is 12.3.0. |
| `python -m unittest discover -s tests -t . -v` | **37 passed**, one suite run, no failures or reruns. |
| Python syntax / `git diff --check` | Passed for the new test modules / tracked edits. |
| Scoped diff against `f9cc6df` | No changes to `app.py`, `invoice_app/`, `sql/`, `evaluation/`, `sample_invoices/`, tracked `data/`, `.env.example`, or `AGENTS.md`. |

Commands above used `tmp/phase1-venv/Scripts/python.exe` through the required RTK
proxy. The environment remains available there for inspection; it is not tracked.
The GitHub-hosted workflow has not run here. No paid APIs, SQL connections, OCR,
ten-invoice evaluation, or live Streamlit actions were exercised.

Known limits remain: the prior live Streamlit run exceeded the extraction tool
limit; the current workbench is not live-verified; drafts/activity are not durable;
catalog identifier conflicts require catalog correction. Mock transaction checks
cannot verify SQL locking, concurrency, constraints, or real rollback. Text fixtures
do not measure OCR. No API, real inventory database, ten-invoice evaluation,
schema/migration, data, or user-facing runtime changes are part of Phase 1.

Current prerequisite observations: Tesseract is absent from PATH (version/languages
not verified); ODBC Driver 18 is enumerated, but its patch version and SQL connectivity
are not verified. Earlier handoff versions are historical, not current observations.

At the close of Phase 1, Phase 2 could begin and had not started. There were no
remaining Phase 1 blockers. Live OCR still needs Tesseract/PATH repair, and live
workbench/SQL/API verification remains separately pending rather than implied by
the offline pass. No Git commit, push, merge, deployment, or publication was performed.

## Phase 2 - complete (2027-01-01)

Starting commit: `1a4f1f8091ec328806b1dba066f6d888be56f349`; initial working tree
clean. Phase 1 was confirmed complete from this record. Only extraction, review
composition, evaluation, their focused tests, configuration, and handoff paths
were inspected; no new repository audit was performed.

### Changes and bounded behavior

- `invoice_app/agent_tools.py` now supplies `build_invoice_agent(path, reading)`
  to both the workbench and evaluation. Extraction exposes only a scanned-page
  OCR retry and deliberately enabled advisory Public-RAG. It no longer registers
  routine supplier/catalog/duplicate SQL tools. `check_invoice_catalog` holds the
  existing Python review matching rules and caches repeated reads within one
  pass, including normalized exact-name reads. Explicit refreshes read afresh;
  approval still revalidates in the unchanged posting transaction.
- `invoice_app/invoice_agent.py` keeps strict Pydantic output, raw/normalized
  proposals, source evidence, and the one shared failed-request retry with SDK
  retries disabled. Independent defaults are 10 total model requests (failures
  included), 8 tool rounds (unchanged), and 16 accepted tool requests (cached and
  parallel requests included). Oversized batches execute no tools. Canonical
  name/JSON-argument caching retains real outcomes, failures, and execution
  timestamps. A batch consisting entirely of requests already seen in that
  extraction stops with a no-progress error. Usage and tool traces survive
  terminal errors. Different invoice text clears the adapter's cache.
- `app.py` retains one invoice-bound agent across reviewer extraction retries,
  uses shared Python catalog checks, and records actual counts and cached/error
  outcomes in its existing activity entries. Approval/quarantine handlers and
  the UI layout are unchanged. `document_tools.py` enforces integer page-only
  arguments and one extra OCR attempt per scanned page, including failed attempts.
  `rag_client.py` keeps advisory behavior with narrow nonempty question arguments.
- `evaluation/evaluate_samples.py` builds a fresh shared agent for each invoice
  and saves full tool records plus actual model/retry/request/execution/cache
  counts, even on failure. Reports separate field correctness, field validation,
  source eligibility, opt-in read-only catalog readiness, and unobserved posting
  eligibility. Validation/source passes are never labeled successful posting.
  New outputs go under unique `evaluation/runs/` directories; an explicit output
  directory must be new. Field-only rescoring retains and labels saved observations
  without new OCR/API/SQL calls. Historical reports/known answers were not rewritten.
- `.env.example` documents model/tool request caps; `docs/DEVELOPMENT.md` documents
  capabilities, count semantics, evaluation output/CLI changes, and focused checks.
  Added `tests/test_extraction_flow.py` and `tests/test_evaluation.py`; extended
  `tests/test_agent.py`. Updated this record, handoff, and checklist.

Removed after targeted reference searches: the superseded SQL model-tool factory
`create_inventory_lookup_tools` (its only two consumers were migrated), local
`_build_invoice_agent` / `_build_agent` factories, `create_inventory_tools_if_configured`,
the old UI `_run_lookup` wrapper, unused imports from these paths, old report-output
constants, and the harness-level `--retry-failed` pass. The adapter now solely owns
the failure retry. Public OCR/advisory factories and existing controlled-action
interfaces remain. **No tracked files or dependencies were deleted.**

### Actual offline verification

| Check | Observed result |
| --- | --- |
| Pre-change fake reproduction | The historical tool-limit error reproduced with 9 fake Responses calls and 8 executions of the same mocked supplier handler. These are reproduction counts, not measured historical live counts. |
| Post-change repeated-loop regression | 2 fake model calls, 1 real mock-handler execution, 1 cached outcome, then a clear no-progress error; outcomes/timestamps retained. |
| Digital extraction fixture | 1 fake model call, no extraction tools and no SQL calls. |
| Repeated two-line catalog fixture | 3 mock read executions and 1 cache hit; an explicit refresh performs fresh reads. Identifier conflicts and duplicate/error outcomes remain visible. |
| Focused suite | `tmp/phase1-venv/Scripts/python.exe -m unittest tests.test_agent tests.test_extraction_flow tests.test_evaluation -v`: **41 passed once**, no failures or reruns. Includes actual workbench handlers with injected fakes and evaluation/report/rescore checks. |
| Syntax and scoped diff review | Touched Python paths parsed; whitespace check passed. Approval/quarantine handlers and protected posting/validation/SQL/data/evaluation artifact paths are unchanged from the Phase 2 starting commit. |

The pre-change reproduction ran once; the focused suite ran once through RTK.
The unchanged posting suite, package setup checks, and ten-invoice OCR evaluation
were not repeated. No paid OpenAI requests, live RAG requests, real database
connections, or live Streamlit checks occurred. Historical **219/225 fields**, **6/10
complete invoices**, and **4/4 incorrect proposals blocked** remain extraction-only
historical results, not Phase 2 results. Source checks in the new flow tests are
mocked; OCR accuracy and live-model completion remain unverified.

Schema/migrations, inventory/approval policy, original data, and saved evaluation
artifacts remain unchanged. Live SQL concurrency/rollback and the current UI are
not newly verified. Usage and failed extraction activity are available in evaluation
output/session events; no new durable draft/activity schema was introduced. The
prior Tesseract/PATH limitation was not rechecked or repaired in this phase.

**Phase 3 can begin.** There are no remaining Phase 2 blockers; Phase 3 has not
started. A live success is not claimed. No commit, push, merge, deployment, or
publication was performed in this phase.

## Phase 3 - complete (2027-01-01)

Starting commit: `01abf4f9a20faa7cee7e71d7d2f86ae403658bb1`; initial working tree
clean. Phases 1 and 2 were confirmed complete from this record and the current
interfaces. Inspection was limited to the requested backend/UI boundaries,
applicable SQL constraints, their callers/tests, and continuation documentation.
No repository audit, schema redesign, or next-phase work was performed.

### Backend authority and source checks

- `invoice_models.py` defines one `InvoiceApproval` dataclass outside the model
  output schema: `approved=False`, reviewer `selected_products`, and an empty
  `create_new_line_numbers` tuple. Workflow and posting both require literal
  `True` approval. Invalid IDs, unknown lines, repeated creation choices, and
  selection/creation conflicts block. Missing approval causes no file movement,
  posting, quarantine, or history write. Non-finite decimals and quantities/costs
  that SQL would round or cannot store exactly are rejected before connection.
- `invoice_workflow.py` accepts that contract; `app.py` constructs it only in
  the reviewer approval handler, preserving mapping and duplicate-recording UI
  calls. `invoice_posting.py` snapshots the choices and revalidates the complete
  proposal and saved source before SQL. Model match IDs/types are ignored as
  authorization. Missing unmatched-line intent blocks creation, including the
  former `None` default. Reviewer selection and explicit creation cannot override
  exact identifiers or conflicting SKU/barcode matches.
- Transaction-scoped duplicate/catalog checks and locks remain. Automatic and
  selected matches are rechecked for active status and conflicting catalog
  barcodes; inactive exact identifiers block fallback. The existing optional
  barcode assignment for an explicit reviewer selection is retained; automatic
  matching gains no new barcode write. Stock, purchase cost, invoice/lines, new
  products, and supplier mapping provenance remain one transaction. Selling price,
  internal SKU uniqueness checks, and the processed-only duplicate guard remain.
- `source_validation.py` distinguishes `confirmed`, `mismatch`, and `unsupported`
  numeric rows. It independently enumerates source rows, requires one-to-one
  corroboration and complete coverage across pages, verifies printed line amounts
  and totals even when omitted by the model, and applies the full checks to both
  OCR readings, including dates/totals/coverage. Evidence pages must agree with
  the item row. Existing ambiguous date/code/price protections remain; whole-code
  boundaries now reject truncated invoice identifiers, and multiple printed dates
  on the date label block rather than selecting the first.
- Supported source layout is deliberately bounded: inline description/codes then
  quantity, unit cost, line amount, using dot decimals; recognized column headers
  or the existing headerless table immediately after `Invoice date:`; optional
  `Currency: JOD`, continuing-page headers/page labels, and conventional
  subtotal/tax/VAT/total labels. Identical ambiguous rows, wrapped descriptions,
  unfamiliar numeric formats, reordered headers, and unknown footer/row text
  block rather than being inferred. New supplier layouts require explicit support;
  this phase does not claim universal invoice parsing or new OCR accuracy.

### Removed code and protected paths

Targeted symbol searches found no caller of `InvoiceActionSession` or
`run_controlled_actions` outside their own module, and no declared external
consumer in the inspected project interfaces. Deleted the obsolete 245-line
`invoice_app/controlled_agent_tools.py`, including its model-selected terminal
actions, validation-token path, fallback action loop, and private-helper imports.
The adapter's private helpers remain because extraction still uses them. Removed
the implicit-creation default and superseded source first-row/boolean-pass helper.
No alternate posting policy or new dependencies were added.

`invoice_quarantine.py` required no production change; focused service checks
verify that its issued statements touch invoice/issue history, never products,
lines, or mappings. SQL schema/migrations were inspected and preserved: unique
internal SKU and non-null barcode, supplier/SKU uniqueness and provenance FK,
per-invoice line uniqueness, decimal/check constraints, and the filtered unique
processed-invoice index. Samples, data, credentials, migrations, and evaluation
history were not modified. `AI_AGENT_SCOPE.md` now describes the actual boundary.

### Actual offline verification and remaining limits

All commands used the existing ignored pinned environment through RTK:

| Check | Observed result |
| --- | --- |
| `python -m unittest tests.test_validation tests.test_posting tests.test_approval_workflow -v` | Initial focused run: **51 passed**, no failures. |
| `python -m unittest tests.test_posting tests.test_validation.SourceValidationTests.test_supported_multipage_table_requires_coverage_on_every_page -v` | **26 passed** after adding three focused cases and retaining the prior automatic barcode-write behavior. This repeats affected posting checks, not the full suite. |
| Final identifier/date review | Two existing source test methods rerun with added truncated-identifier and multiple-date subcases: **2 passed** after the corresponding safety fix. |
| Distinct checks across these runs | **54 passed**: 23 field/source, 25 posting/matching/connection, 6 workflow/quarantine/interface checks. |
| Regression boundaries | Missing/false approval, implicit creation, model IDs, malformed/conflicting choices, identifier precedence/conflicts, inactive matches, missing/reused/ambiguous/uncovered source rows, unsupported numbers/headers/footers, line/totals mismatch, second OCR disagreement, multi-page coverage, duplicate skip before stock, failure/rollback calls, SKU collision bounds, mapping provenance, unchanged selling price, quarantine success/failure, actual reviewer handlers with fakes. |
| Syntax and scoped diff review | All 8 changed Python files parsed; whitespace check passed. Changed paths are limited to the requested runtime boundaries, focused tests, and documentation. |

The offline guards prohibit network/model clients, real SQL connections, document
opening, and OCR subprocesses. Reader/SQL/UI/filesystem operations were injected
fakes; no paid API, live SQL, real inventory files, live Streamlit action, full
suite, or OCR evaluation was run. Mock rollback/locking assertions do **not** prove
SQL Server concurrency, constraint enforcement, or actual rollback. Those require
an authorized isolated integration run. The current workbench is interface-checked,
not newly live-verified; historical extraction scores remain historical.

No remaining Phase 3 implementation blocker is known. **Phase 4 is ready to begin
when requested and has not started.** Live SQL/OCR/API/workbench verification and
support for additional supplier layouts remain separately pending. No commit,
push, merge, deployment, publication, or destructive operation was performed.

## Phase 4 - complete in code; isolated SQL and deployment gates remain (2027-01-01)

Starting commit: `275892ddd3976106ef9759d3da06ffc584474647`, clean working tree.
Phases 1, 2, and 3 were confirmed complete from this record and the current
approval/transaction boundaries. Inspection stayed within the requested runtime
files, directly affected agent request boundary, SQL/configuration, focused
offline fixtures, and continuation documentation. No repository audit or full
suite/OCR evaluation was repeated. One app and one SQL Server remain.

### Implemented boundaries

- `invoice_app/access.py`, `.streamlit/config.toml`: local OS-user trust and
  loopback binding by default. Server actions independently require read/review/
  post capabilities; posting requires all three. Effective non-loopback binding
  and non-local deployment mode fail closed. The app does not authenticate
  proxy headers or accept client/model-supplied actors. No trusted shared
  provider configuration was found: project/user Streamlit secrets files were
  absent and recognized identity environment names were absent (values were not
  read). **External sharing remains disabled**, with an explicit trusted-identity
  integration blocker. No custom passwords or hosting infrastructure were added.
- `database.py`, `.env.example`: independent encryption/certificate trust flags,
  encrypted and verified by default; production refuses either encryption-off
  or trust bypass, even on explicit settings objects. Explicit self-signed local
  development remains available. ODBC values are escaped, password repr is
  suppressed, and driver connection errors do not expose details. Existing
  configured Windows/SQL credentials are used without privilege fallback;
  runtime least-privilege grants are documented, not claimed applied or verified.
- `review_drafts.py`, migration **004_review_drafts.sql**, and matching fresh
  schema addition: one `ReviewDrafts` table with UUID, canonical source/hash,
  versioned bounded snapshot, mapping choices, last actor, status/timestamps,
  optimistic version, and FKs to existing invoice/run records. Uploaded/reading
  state is saved before extraction; returned proposals and mapping changes are
  saved before approval. Saved reviews restore proposals/evidence/choices without
  another paid extraction. Changed files, stale versions, unsaved proposals, and
  different reviewer choices block terminal writes. Agent OCR page attempts are
  reserved in SQL before execution, including failures, so restart cannot reset
  the one-extra-reading budget. Approval itself is never resumed as permission.
- `invoice_posting.py`, `invoice_quarantine.py`, `invoice_workflow.py`: lock the
  durable draft and atomically link its terminal status/target to the existing
  SQL invoice and inventory/issue transaction. Files remain in inbox until SQL
  commits. Separate bounded reconciliation checks hashes and moves files, then
  records history with its SQL marker in the same transaction as `AgentRuns`.
  Retrying file/history completion never reposts stock. A lost commit response
  is not called a rollback and does not automatically quarantine/move an invoice.
  Existing full-invoice checks, selected products, exact identifiers, Decimal
  values, SKU uniqueness, mapping provenance, processed-only duplicate behavior,
  and unchanged SellingPrice remain. Lower services now require a saved draft;
  the workflow supplies it and owns reconciliation. No alternate posting route.
- `app.py`: SQL-backed saved-review/resume, immediate mapping saves, retry-save
  without extraction, reload after an unknown SQL outcome, terminal file/history
  recovery, and bounded registration of untracked inbox uploads. Terminal results
  display reconciliation warnings. UI events/catalog caches/active clients remain
  presentation state, with at most 100 activity entries. Upload names are bounded
  and written exclusively so an existing local file cannot be overwritten.
- `resource_limits.py`, `document_reader.py`, `invoice_agent.py`, `rag_client.py`:
  25 MB, 20 pages, 450 DPI, 40M pixels per page/photo/embedded image, 200M rendered
  and unique embedded pixels per document, 200 image references, 30K text/page,
  100K text/invoice, 500K serialized request characters, 4K tool arguments, 20K
  tool output, and hard model/tool ceilings. RAG questions are capped at 2K
  characters; responses at 128K bytes, 20 sources/evidence items, and 20K context
  characters. Oversize required data blocks instead of silent truncation. OCR
  stdout is file-backed and read with a ceiling; existing timeouts remain.
  Draft JSON is capped at 1 MB; stored tool traces are compact metadata without
  full arguments/results. Native decoding is not claimed to be a parser sandbox.

### Removed and preserved

After targeted caller searches, removed the old workflow `_move_to_processed`,
`_restore_to_inbox`, `_safe_inbox_file`, `_quarantine`, `_posting_result`,
`_quarantine_result`, and `record_terminal_run` helpers and unused `record_run`
opt-out. Removed quarantine's precommit rename/restore logic and unused folder
constant. Removed independent history-connection/commit handling; its only caller
now uses the reconciler's transaction. Removed the obsolete error-attached-result
UI branches/exception field, unused posting import, redundant presentation-state
assignments, and duplicate upload size constant. Session state still holds the
active view, agent/cache, and transient activity; it is not lifecycle authority.
No dependency or historical migration/report was deleted.

Untracked only `data/inbox/20261213_123037_be620b16_invoice_10_sunrise_cafe_scan.pdf`
with `git rm --cached`. Its file bytes differ from the named sample, so byte hashes
alone did not classify it. `sample_invoices/README.txt` explicitly labels all
samples fictional. A controlled PyMuPDF comparison of those two files confirmed
one identical full-page render (150 DPI, 1241x1754; pixel hash
`49b151b641b3a354c3f9365f585d3cc02e2ccaa2d673eca3113f0295d17807fa`), identical
original embedded image pixels (1489x2105; hash
`2afe3b779b46fe0b4cb295b5ab041302afc86b9904bd7f33a07684e6aa02f824`), empty text,
and no drawings/annotations. It is a disposable fictional working copy. The local
file, canonical sample, and Git history were preserved. Working folders remain
ignored; Streamlit secrets/private-key files are now ignored as well.

### Actual offline verification

All checks used the existing ignored pinned Python environment via RTK. New
`tests/test_phase4.py` adds **23** controlled checks. Existing posting/workflow/
agent/composition fixtures were updated to the durable boundary and safe errors.

| Check | Actual result |
| --- | --- |
| Initial focused 81-check attempt | Stopped in setup: the offline subprocess guard caught a lazy Streamlit import. No production checks executed. The harness now injects a minimal configuration facade instead of starting the Streamlit runtime. |
| Corrected focused run: Phase 4, posting, approval workflow, agent, composition | 77 passed; four fixture/expectation errors remained (strict fake tool schema, missing permission injection in two actual-handler tests, generic safe tool-error expectation). |
| Four affected checks after fixture fixes | 4 passed. |
| Follow-up after durable OCR reservation/history cleanup and three new cases | 20 passed. |
| Final affected run after service draft requirements, actual OCR reservation handler and bounded OCR-output case | **44 passed**, including all 23 Phase 4 checks, 12 posting checks, 6 approval/quarantine/UI checks, 2 extraction-handler checks, and malformed-tool arguments. |
| Recovery-only follow-up after making pending warnings actionable | **4 passed**; repeated recovery checks, no new distinct cases. |
| Final audit-cap follow-up | **3 passed** after applying the same snapshot byte cap to OCR reservations, saved choices, and terminal metadata; includes an oversize terminal snapshot blocked before SQL. Existing methods/subcases, no new distinct checks. |
| Distinct checks passing across focused runs | **87**. This is not a full-suite run and repeated methods are not counted twice. |
| Final syntax / whitespace review | All 18 changed Python paths compiled successfully; `git diff --check` passed. |
| SQL files | Fresh-schema/migration-004 contract text parity checked offline; neither was executed. |
| Disposable PDF classification | Two read-only render/image comparisons; no OCR, extraction, real invoice, or paid request. |
| Local file/configuration preservation | Original inbox byte hash unchanged after untracking; loopback/CORS/XSRF TOML parsed successfully; Git ignore rules confirmed for working folders, dotenv and Streamlit secrets, and private keys. |

Checks cover server-side denial before files/SQL, production transport rejection,
snapshot/evidence/choice round-trip, actual UI restore without extraction,
optimistic versions and changed hashes/choices, durable OCR attempts, terminal
reload without posting, all three terminal file moves, retry after rename but
before SQL flag, missing/conflicting file preservation, independent history/file
failures, marker-based history idempotency, bounded inputs, existing posting
rollback/duplicate contracts, and actual reviewer handlers. Filesystem recovery
uses disposable non-invoice bytes in temporary directories; SQL/model/UI clients
are recording fakes. These checks do **not** establish real SQL lock behavior,
concurrency, constraints, commit acknowledgement behavior, or runtime grants.

The main final focused command was:

```text
rtk proxy tmp/phase1-venv/Scripts/python.exe -m unittest tests.test_phase4 tests.test_posting.PostingTests tests.test_approval_workflow tests.test_extraction_flow.CompositionTests.test_workbench_reuses_the_shared_invoice_agent_and_ocr_cache tests.test_extraction_flow.CompositionTests.test_workbench_retains_failed_run_tool_outcomes_and_usage tests.test_agent.AgentTests.test_unknown_tool_and_malformed_arguments_never_reach_handler -v
```

### Remaining gates and Phase 5 readiness

Migration 004 is **unapplied**. An authorized isolated SQL run must verify schema,
two-session approval/save races, duplicate posting, rollback/unknown commit
recovery, history-marker concurrency, file recovery, and runtime permissions.
Trusted SQL certificate/name verification and live Streamlit restart/resume remain
unverified. No real SQL database, paid OpenAI/RAG, real invoice, OCR evaluation,
deployment, commit, push, or merge was used in this phase.

Shared deployment remains a separate **production blocker**: trusted identity,
identity-to-review/post permissions, and ingress/TLS configuration are not
available or implemented. Retention is also unresolved: only necessary bounded
resume/audit data is stored, but business retention/archival/deletion periods,
backup/restore policy, and capacity monitoring still need an owner. No automatic
purge was invented. Historical lifecycle inconsistencies are preserved for
operator investigation rather than automatically rewritten. A provider response
lost before its SQL snapshot commit cannot be recovered atomically; Uploaded
drafts never automatically repeat paid extraction.

See `PHASE4_OPERATIONS.md` for configuration, least privilege, state/recovery
contracts, limits, retention, and operator steps. **Phase 4 implementation is
complete; Phase 5 can begin when requested**, with the isolated SQL and external
deployment gates explicitly carried forward. Phase 5 has not started; stop here.

## Phase 5 - complete (2027-01-01)

Starting commit: `6c5d5fcdf06e263e62e8505c28708acfddc46857`, clean working tree.
Confirmed Phases 1–4 from this record and the current review, workflow and posting
boundaries. Used the recorded original audit context (`f9cc6df`, 1,049-line app);
did not repeat the audit. Phase 4 had grown the entry point to 1,098 physical lines.
Inspection stayed with requested modules, their direct consumers, offline fixtures,
configuration/dependency declarations and continuation documentation.

### Changes and preserved boundaries

- `invoice_review.py` is the single cohesive review service. Its `ReviewState`
  dataclass replaces the active UI dictionary; it owns upload staging/registration,
  saved review restoration, reading/extraction orchestration, retries, durable OCR
  reservations, catalog checks/search, product choices, readiness and reviewer
  terminal actions. It has no Streamlit import, renderer or session-state access.
  The optional context factory provides the existing progress spinners, with a
  no-op default for ordinary Python callers. Events remain bounded and transient.
- `app.py` composes actions and renders the existing tabs, forms, tables, labels,
  evidence, source text and results. Business handlers no longer live in the app.
  Shared initial/failed-upload read/extract logic saves the reading before any
  extraction and the proposal before catalog approval. Explicit extraction retry
  still retains the invoice-bound agent/cache and clears choices only on success.
  Saved proposals, changed versions and terminal outcomes restore from SQL instead
  of silently repeating paid extraction. Initial failures retain whole-invoice
  quarantine; an explicit proposal retry failure stays available for review.
- `inventory_lookup.match_products` and `apply_product_choice` are the canonical
  pure policy for exact supplier SKU/barcode precedence, conflicting IDs, fallback
  normalized-name matches, ambiguity and explicit selections/creation. Reviewer
  intent can override a name match, never conflicting exact identifiers. Readiness
  now uses the same decision that posting already enforced, so stale selections
  cannot make a conflicting row appear ready. Inventory behavior is unchanged.
- `invoice_posting.py` supplies independent fresh facts from its existing locked
  queries to that policy. All SQL queries/transactions stay in their original
  owners. Kept active-product and barcode rechecks (including both selected-product
  reads), source/proposal/approval/draft validation, processed-only duplicate locks,
  explicit creation, unique internal SKUs, Decimal stock/cost, mapping provenance,
  commit/rollback handling and unchanged SellingPrice. No workbench cache can
  authorize stock writes. `invoice_workflow.py` and `review_drafts.py` were inspected
  and left unchanged; snapshot version 1, terminal/recovery semantics and public
  posting/workflow/approval signatures remain.
- `CatalogProduct`, `ProductMatch` and `CatalogCheck` are small dataclasses beside
  existing Pydantic/dataclass models, without inheritance or an interface hierarchy.
  Search and matching use typed values; UI display labels are no longer input to
  product-selection logic. Existing individual lookup dictionary contracts remain.
  Evaluation converts the typed catalog result at its JSON boundary and retains
  CLI/report/eligibility behavior; historical result artifacts were not rewritten.
- Merged the two responsibilities of `agent_tools.py` into existing owners:
  `invoice_agent.build_invoice_agent` and `inventory_lookup.check_invoice_catalog`.
  Migrated workbench, evaluation and test imports; deleted the old module, with no
  forwarding implementation retained. Tool factory imports are local because OCR
  and RAG schemas themselves use the adapter's `AgentTool`. Provider/model,
  extraction instructions, request limits and retry/cache behavior are unchanged.
- Updated README, development architecture, AGENTS current status, handoff and
  checklist. Historical milestone/evaluation evidence remains; obsolete current
  instructions about action tools and session-only drafts were corrected or marked
  historical. No schema, migration, fixture, invoice, local data or secret changed.

### Removal evidence and intentionally retained candidates

Targeted `rg`/`git grep HEAD` groups covered definitions/imports/direct consumers,
Streamlit and evaluation entry points, tests, current/historical docs, requirements,
CI and tracked configuration; no fresh repository audit was performed.

| Removed/replaced group | Reference evidence and reason |
| --- | --- |
| `agent_tools.py` | Its only live imports were app/evaluation and their tests. Both functions moved into existing responsibility owners; all imports and current development instructions migrated. Historical Phase 2 references retained as evidence. No declared external plugin/CLI interface was found. |
| App review orchestration and three read/extract paths | Private handlers were called only by the workbench and AST-based offline harnesses. Replaced with one review service and one read/save/extract/save sequence, preserving distinct retry/quarantine outcomes. Migrated tests to direct service calls; removed the AST harness rather than keeping it alongside the replacement. |
| Duplicate matching branches | Replaced review and posting decisions with the shared pure policy. Locked SQL reads, active/barcode/source checks and write guards retained deliberately. |
| `_retry_catalog_checks` wrapper | Only workbench caller; it cleared errors immediately overwritten by catalog checks. UI now calls the existing service action directly. |
| `posted_issues`, active-view `supplier_id` | Original `posted_issues` had one assignment and no reader; SQL issue history and the event issue count remain. Active-view supplier ID was assigned and read only by a migrated test; supplier identity still lives in the catalog result and real lookup/posting paths. |
| Mixed-label catalog adapter, unused imports/binding | Only UI/mapping consumers of the display dictionaries; typed products remove dual-key fallbacks. Scoped symbol/reference checks removed obsolete test AST/import dependencies and the unused caught tool exception name; safe generic error output remains unchanged. |
| Terminal caption branch inside review | An earlier terminal-result return made it unreachable. Actual terminal result rendering remains before that return. |
| Legacy controlled agent actions | Already deleted in Phase 3 (245 lines); reference search found historical docs only, so no duplicate deletion or fabricated savings claimed. |

Retained `OpenAIInvoiceAgent.extract_file`, database setup/read helpers
(`ensure_database`, `apply_schema`, `verify_read` and their helpers), and SDK output
conversion fallbacks. Some have no direct current app caller, but the original
protected-interface record or operator guidance identifies them as public/manual
interfaces, or SDK use remains plausible. Absence of an internal caller is not
sufficient deletion evidence. `inventory_service.generate_internal_sku` has live
posting/test consumers; it is not an abandoned wrapper. Workflow quarantine entry
points have live review consumers. All six direct dependencies have actual runtime
imports; constraints are the reproducible transitive snapshot. **No unused
dependency declaration was confirmed**, so requirements/constraints were retained.

### Compact physical line/module summary

Counts use physical `splitlines()` against starting HEAD, without targeting a
line-count threshold. Tests/docs are excluded from this application/evaluation table.

| Path | Before | After |
| --- | ---: | ---: |
| `app.py` | 1,098 | 621 |
| `invoice_app/agent_tools.py` | 151 | deleted |
| `invoice_app/invoice_review.py` | — | 477 |
| `invoice_app/inventory_lookup.py` | 165 | 321 |
| `invoice_app/inventory_views.py` | 187 | 180 |
| `invoice_app/invoice_agent.py` | 438 | 463 |
| `invoice_app/invoice_models.py` | 314 | 346 |
| `invoice_app/invoice_posting.py` | 492 | 460 |
| `evaluation/evaluate_samples.py` | 349 | 350 |
| **Changed application/evaluation paths total** | **3,194** | **3,218** |

The entry point loses 477 lines; named review/catalog state and the shared policy
make implicit contracts explicit. Overall these paths grow by 24 lines, rather than
claiming code movement as deletion. Runtime Python file count including `app.py`
stays **20 → 20**: one cohesive review module replaces the scattered composition
module. Added `tests/test_review.py` (12 behavior checks); adapted four existing test
modules and the evaluation consumer. Six current project/instruction documents
were updated. No new folders, dependencies, framework or alternate implementation.

### Focused offline verification and next phase

Authorized command through RTK and the existing pinned ignored environment:

```text
rtk proxy tmp/phase1-venv/Scripts/python.exe -m unittest tests.test_review tests.test_extraction_flow tests.test_posting tests.test_approval_workflow tests.test_phase4 tests.test_evaluation -v
```

- Initial focused run: **90 checks, 89 passed, one test-fixture error**. The new UI
  fake returned zero columns; supplying fake columns fixed it. Only that check
  reran and passed; no production change was required for the error.
- After final removal of unused active supplier state/redundant catalog-retry
  wrapper: the two affected catalog/UI composition checks passed. **90 distinct
  checks passed overall**; there was no repeated full focused run or full-suite run.
- Migrated one old evaluation assertion to Phase 4's already-existing generic
  tool-error output; production error redaction did not change.
- Final scoped Python syntax, unused-import inspection and `git diff --check`
  passed. The new service contains no Streamlit rendering/session-state references.
  Diff review confirms workflow/durable snapshots, SQL/schema/migrations, samples,
  historical evaluation artifacts, dependency pins and local working data unchanged.

The guards reject real network/model/database connections, document opening and OCR.
SQL/reader/model/UI dependencies were fakes. Disposable upload/recovery tests use
temporary non-invoice bytes. These checks do not establish SQL Server locking,
concurrency, constraints, real rollback, actual unknown-commit behavior, OCR accuracy,
paid API completion or live Streamlit behavior. No paid API, RAG, live SQL, OCR run,
real invoice, deployment, publication, commit, push or merge was performed.

**Phase 5 is complete; Phase 6 is ready for its separately requested scope and has
not started.** Carry forward migration 004 (unapplied), isolated SQL race/rollback/
recovery verification, live restart/resume, trusted SQL transport/runtime grants,
shared identity/authorization/ingress and retention/backup policy. External sharing
remains disabled. See `PHASE4_OPERATIONS.md` for those existing operational gates.
