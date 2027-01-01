# Refactor progress

## Final implementation status (2027-01-01)

**All six phases are implemented.** This table and the final Phase 6 acceptance
record supersede older “next phase / not started” milestone notes, which remain
as historical evidence. There is no seventh refactoring phase. Implementation
completion is not a production-readiness or deployment claim.

| Phase | Implementation | Verification evidence and remaining limits |
| --- | --- | --- |
| 1: reproducible foundation | Complete | Historical fresh Windows/Python 3.11.8 pinned install, dependency/import checks and 37 offline checks passed. Hosted CI not observed here. |
| 2: bounded extraction/evaluation | Complete | 41 focused fake-only checks passed; repeated-tool reproduction reduced from 9 requests / 8 executions to 2 / 1 before no-progress termination. Live extraction/evaluation not revalidated. |
| 3: deterministic approval/source/posting | Complete | 54 distinct focused offline checks passed. Complete source rows, totals, explicit approval and atomic write contracts retained. Real SQL constraints/concurrency/rollback not established. |
| 4: local protection/durable lifecycle | Implemented; operational gates pending | 87 distinct focused offline checks passed. Migration 004 remains unapplied; SQL recovery/races, certificates/grants, trusted shared access and retention/backup remain release gates. |
| 5: modular review/shared matching | Complete | 90 distinct focused offline checks passed. `app.py` is presentation/composition; review and matching live in existing Python owners. Full live workbench remains NOT VERIFIED. |
| 6: final bounded work/native startup | Implemented; release verification pending | 106 distinct focused offline checks passed, including 19 new Phase 6 methods; fake operation comparisons and dependency consistency passed. SQL setup, external services, OCR/LLM and complete UI checks remain NOT VERIFIED. |

Counts belong to each milestone and overlap; do not sum them into a fabricated
cross-phase coverage number. See each record below for actual attempts and limits.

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

## Phase 6 - implemented; release verification pending (2027-01-01)

Starting commit: `328c4a5eeccf7cb6d57c134533a3e17aad801f91`, clean working tree.
Read AGENTS/RTK, handoff, checklist and the phase record. Confirmed Phases 1–5 from
their records and inspected the residual lookup/posting, reader/source-validation,
limits, optional context, configuration/dependencies, schema and startup paths,
plus their immediate consumers/tests. No repeated repository audit, full test
suite, expensive benchmark, framework, Docker, service, database or agent delegation.

### Final changes and boundaries

- `inventory_lookup.py`: `find_products_by_exact_names` groups all review name
  fallbacks in one streaming active-catalog read. The public singular lookup
  remains an adapter. Shared `group_exact_names` preserves the exact NFKC /
  casefold / ASCII-token algorithm and all ambiguous candidates, retaining only
  requested-name candidates instead of a full fetched catalog list. Identifier
  matches/errors/conflicts still prevent fallback. One real batch outcome is
  recorded; the activity log does not fabricate per-line SQL executions/cache hits.
- `invoice_posting.py`: name facts load lazily once under the existing UPDLOCK /
  HOLDLOCK transaction, only when a fallback is needed. Products created by earlier
  lines are added to those name facts. Posting does not import workbench results
  or cache stock quantities. Duplicate checks, exact SKU/barcode queries (including
  inactive/conflicting identifiers), active/barcode rechecks, explicit reviewer
  approval/creation, new-SKU uniqueness, Decimal stock/cost, mapping provenance,
  all-or-nothing commit/rollback and unchanged SellingPrice remain. Intervening
  supplier mappings and barcode writes still receive fresh SQL reads. The choice
  was the smallest name batch, not a persistent cache or normalization column.
  **One O(catalog) scan still exists per pass that needs names**, with broad
  transaction locks; real lock/query cost remains NOT VERIFIED. There is no
  measured justification for a more invasive indexed normalization/backfill path.
- `document_reader.py`, `source_validation.py`, `review_drafts.py`: bounded
  streaming source hashing replaces the full-file hash copy and is shared through
  the preserved draft `file_hash` interface. A fresh posting-source check hashes
  before and after reading. The independent 350-DPI pass reuses native PDF text
  only from that same fresh check, with unchanged bytes and page numbering/count;
  scanned pages still have separate 300- and 350-DPI observations. Saved readings,
  an agent OCR result or model confidence cannot corroborate themselves. Existing
  retry success/failure caching and durable attempt reservation remain unchanged.
  All row/date/total/code/page/coverage checks still run on both readings.
- `resource_limits.py`: centralized 30-second OCR process timeout is retained;
  a cooperative document deadline is 600 seconds (20 × 30) and limits the next
  OCR process to remaining time. Existing 25 MB, 20-page, 450-DPI, 40M page / 200M
  document pixel, embedded-image, 30K page / 100K invoice text, request, argument,
  response and snapshot ceilings remain. Native decoding is not a process sandbox
  or a hard interruptible wall-time guarantee. Source checks add two bounded
  integrity-hash file reads; no overall file-I/O or OCR-time saving is claimed.
- `rag_client.py`: disabled by default; integer timeout 1–30, validated HTTP(S)
  URL without URL credentials/query/fragment, HTTPS for non-loopback endpoints,
  optional secret-hidden `RAG_API_KEY` (X-API-Key) or `RAG_BEARER_TOKEN` (Bearer),
  mutually exclusive. No redirects or automatic retries. Strict nonempty text
  answer, optional text search mode, string/object source/evidence lists capped
  at 20 each, finite JSON, 2K question, 128K byte and 20K context limits. Context
  remains untrusted/advisory and cannot authorize writes. The urllib timeout is a
  network timeout, not an invented whole-process deadline. No service was enabled.
- `database.py`, `sql/schema.sql`: manual `initialize`, `status`, and `migrate`
  commands, never called by app startup. Empty-database initialization is guarded;
  the fresh snapshot includes all historical migrations and schema version 4.
  Unversioned installations require an explicitly inspected completed baseline;
  basic object/provenance/index probes reject inconsistent claims. The version
  marker and ordered pending DDL are in one SQL transaction with an operator
  application lock. Versions beyond the supported schema are rejected. The marker
  is not a full drift detector or a substitute for inspecting index keys/filters,
  constraints and columns. All historical migration files remain unchanged.
  **No database or migration was touched.** Legacy mappings without real source
  provenance and existing processed duplicates require operator investigation;
  no invented backfill, weakened constraint or automatic data cleanup is added.
- `requirements.txt`: Pillow 12.3.0 promoted from the unchanged constraint snapshot
  to a direct declaration because photo validation imports PIL. Seven direct
  dependencies, no new installed package, no changed pin and no unused dependency
  proven. CI import declaration includes PIL; hosted CI remains NOT VERIFIED.
  `.env.example` names the selected `gpt-4o-mini` and documents optional RAG auth;
  no secret values were printed and no local configuration or data was changed.
- README/development/operations give native Windows/Python/Streamlit commands,
  SQL/Tesseract/ODBC prerequisites, separate new/existing database sequences,
  runtime versus schema-admin access, trusted transport, local file permissions,
  and controlled-deployment gates. App binding/CORS/XSRF and local permission
  defaults remain. A private local working copy is required for controlled invoice
  storage, instead of a publicly shared/synced invoice folder. Shared access remains
  disabled pending trusted identity and ingress. Handoff/checklist/AGENTS now name
  all six phases implemented and preserve the actual verification blockers.

### Scoped cleanup evidence

Targeted `rg` references covered definitions and their lookup/posting/source/draft
consumers, focused fixtures and current guides, plus the scoped Git diff. No
blanket “no internal caller means unused” deletion was used.

| Removed/replaced | Reference evidence and retained contract |
| --- | --- |
| Repeated exact-name scan/filter loops | Review's singular loop and posting's private `_find_by_exact_name` had only the inspected batch/posting consumers. Replaced by `group_exact_names` and batch readers; public `find_product_by_exact_name` remains. No duplicate SQL/Python normalization algorithm was added. |
| Old name-specific cache-argument branch and temporary argument copy | The only live catalog name operation is now one batch. Removed the unreachable singular-name special case; identical supplier/code/duplicate reads still reuse pass-local outcomes. |
| Full-file draft hash implementation and its `sha256` / size imports | Draft `file_hash` callers still use their existing interface and error boundary; source/draft paths share the bounded reader helper instead of duplicating byte-copy hashing. |
| Redundant RAG environment URL/timeout checks | Validation is centralized on settings construction, including explicit settings objects. Removed the duplicated range/empty checks and superseded direct-urlopen import; HTTP errors remain safely reported. |
| Outdated active setup instructions | README now includes configuration and SQL preparation before app use; operations uses ordered operator setup rather than an untracked manual migration step. Historical milestone records remain marked historical. |

**No tracked files were deleted in Phase 6.** No fixture, sample, independent
source/posting check, migration, constraint, historical evaluation/report, public
setup/read/extraction/lookup interface or user data was removed. The prior phases'
documented module deletions remain preserved in their own records. Private text /
decimal helpers at quarantine/posting boundaries and source normalization were
kept where their validation/error contracts support independent safety checks.

### Actual offline evidence

Used the existing ignored pinned Windows environment through RTK. Added
`tests/test_phase6.py` with **19 methods**; adapted the affected lookup/streaming,
source-hash, URL-fixture and schema-contract fixtures in four existing test files.
The focused selection guards database/network/model/document/OCR execution and
uses temporary non-document bytes, recording SQL mocks and an in-memory HTTP stub.
The final review also closed an offline-harness gap: the initial two schema
fixtures reached the database environment loader before missing-settings errors.
They did not reach SQL. `tests/helpers.py` now patches the database and RAG dotenv
aliases as well as the existing agent/access aliases, so future checks cannot
implicitly load a developer's local configuration. No secret values were printed.

| Observation | Actual result |
| --- | --- |
| Initial focused selection (Phase 6, posting, validation, extraction composition, Phase 4) | 106 methods: **102 passed**, 2 fixture errors and 2 fixture failures. |
| Cause and affected-only correction | One new mock needed `autospec` for its callable name; two initialization fixtures needed explicit dummy settings so no environment configuration was loaded; the old schema-tail assertion needed to isolate the unchanged ReviewDrafts contract before the new version marker. **All four affected checks passed** on rerun; no production failure was hidden. |
| Distinct checks passing | **106**, including all 19 new methods. No full-suite run or repeated focused suite. |
| Review name fixture: three distinct targets, four catalog rows including full-width Unicode / ambiguous name | Three individual lookup reads → **one batch read**, identical complete candidates and unmatched result; explicit refresh saw changed stock display. Streaming path did not call `fetchall`. |
| Posting comparison against the actual starting-HEAD functions, same three existing name-only lines | **16 → 14 fake SQL statements; 3 → 1 locked name scans**. Three per-line active-product checks and all three stock updates remain. No real SQL, timings or runtime-speed claim. |
| Same-transaction creation fixture | Two normalized-equivalent lines share one explicitly created product; one locked name scan, one product insert, two stock updates, one commit. |
| Three-page reading fixture: two native pages, one scanned page | Unoptimized two full passes: **6 page-reading calls**; scoped native reuse: **4**. Document opens **2 → 2**, OCR observations **2 → 2** at 300/350 DPI. These are fake calls, not OCR accuracy or elapsed-time measurements. |
| OCR/hash/resource guards | Changed bytes/page counts, deadline exhaustion, total-text overflow and hash-byte overflow block. Existing page/pixel/request/tool caps and source mismatch/coverage/totals checks passed in the focused selection. |
| RAG contract | In-memory response stub verified POST path/body, three auth variants, timeout forwarding, disabled default, invalid settings, shape/byte/item/context rejection, failure/no-retry and redirect denial. No HTTP server or external request used. |
| SQL setup contract | Recording fakes checked empty-only init, explicit baseline, migration 004 only after baseline 3, version no-op/future denial, marker ordering, context rollback/close on DDL failure and basic baseline probes. This does not establish real SQL transaction or lock behavior. |
| Dependency consistency | Existing pinned environment `python -m pip check`: **No broken requirements found**. No package installation or version change. |
| Final affected posting checks | After a readability-only simplification of the fallback expression, three affected checks (locked batch count, same-invoice creation and ambiguous names) passed. Repeated methods, no additional distinct checks. |
| Offline environment-loader guard follow-up | After patching the two missing dotenv aliases, the three affected initialization/RAG/default-transport checks passed. Repeated methods; no additional distinct checks or real configuration output. |
| Final syntax/import/configuration review | All **14 changed/new Python paths** parsed; scoped import-name inspection found no unused imports. Installed metadata matched all **7 direct pins**. Sample environment and Streamlit TOML checks confirmed selected model, RAG off, encrypted verified SQL defaults, loopback/CORS/XSRF and 25 MB upload limit. These static configuration checks did not load real `.env`. |
| Operator CLI / whitespace | `python -m invoice_app.database --help` displayed the expected explicit actions without connecting. `git diff --check` passed. Existing Windows CRLF conversion notices are not runtime or whitespace failures. |

Main authorized selection:

```text
rtk proxy tmp/phase1-venv/Scripts/python.exe -m unittest tests.test_phase6 tests.test_posting tests.test_validation tests.test_extraction_flow tests.test_phase4 -v
```

The four failed fixtures reran by individual method name; the final affected
posting and environment-loader checks above followed their scoped edits. The ignored
one-shot `tmp/phase6_counts.py` compiled only `post_invoice`, `_resolve_product`,
and `_find_by_exact_name` from `git show HEAD:invoice_app/invoice_posting.py`,
then used the same guarded fake fixture for both versions; command:
`rtk proxy tmp/phase1-venv/Scripts/python.exe -m tmp.phase6_counts`.
Tests cover the lasting behavior without depending on that historical HEAD or
the ignored experiment script. No historical artifact was rewritten.

### Final lightweight acceptance and release gates

Review uses this progress record, scoped Git diff and relevant changed files only.
No production-ready score, deployment success or real runtime speedup is asserted.
The stack is still one modular monolith and no further implementation phase is
planned. All requested implementation work is complete; the following acceptance
and operational gates remain **NOT VERIFIED / unresolved**:

1. Separately authorized **isolated SQL**: fresh initialization and the actual
   legacy upgrade/baseline, version/no-op behavior, concurrent setup and DDL
   rollback; inspect full keys/filters/constraints and mapping provenance.
   Migration 004 and the version marker remain unapplied.
2. Isolated posting/review concurrency, duplicate-post races, same-invoice mapping
   behavior on real SQL collation, transaction locks/rollback, unknown commit,
   optimistic saves/OCR reservations and terminal file/history recovery. The
   broad locked name scan's real contention/cost is also NOT VERIFIED.
3. Dedicated runtime grants, trusted SQL certificate/name verification and
   production configuration; actual current Tesseract/PATH, English data, ODBC
   patch and server availability were not probed in this phase.
4. Authorized OCR/LLM evaluation, external Public-RAG contract (if it is needed),
   and the complete Streamlit upload/review/map/approve/post/duplicate/quarantine
   plus restart/resume/recovery flow. Fakes do not establish these outcomes.
5. Shared identity-to-review/post authorization and TLS ingress are absent;
   external sharing remains disabled. Retention/archival, secure local storage,
   backup/restore and capacity policy still need an owner. No automatic purge
   or authentication infrastructure was invented.

No external RAG, SQL, OCR/LLM evaluation, paid request, real invoice, deployment,
publication, Git commit, push or merge occurred. Local data/credentials and all
historical migrations/evaluation evidence remain intact.

## Release stabilization after final review of 29ff0ab (2027-01-01)

Started at clean `29ff0ab`. All six refactor phases remain complete. Inspection
was limited to startup/UI, access checks, migration 004, schema/version setup and
their current project guides. No new architecture, dependencies or features.

### Compatibility fixes

- `app.py`: removed unsupported `st.tabs(on_change="rerun")` and tab `.open`
  guards. Standard `with tab:` contexts preserve Workbench, Inventory and Invoice
  history and their existing widgets/actions. Streamlit 1.52.2 eagerly renders
  all tabs, so the existing bounded inventory/history reads run on each rerun.
- Removed the unsupported `alt` keyword at all eight dataframe sites, retaining
  tables, columns, width, selection, captions and review/posting actions.
- The actual AppTest startup exposed another confirmed blocker:
  `st.title(icon=...)` raises TypeError in 1.52.2. Moved the same material receipt
  icon into the title's Markdown text. No UI redesign or version upgrade.

### Actual lightweight verification

Used the existing pinned `tmp/phase1-venv` environment, version **1.52.2**.
One-off scripts/logs remain ignored under `tmp/`; no test suite was executed.

```powershell
rtk proxy tmp/phase1-venv/Scripts/python.exe -m tmp.release_smoke
rtk proxy tmp/phase1-venv/Scripts/python.exe -m tmp.release_server_smoke
rtk proxy tmp/phase1-venv/Scripts/python.exe -m invoice_app.database --help
rtk git diff --check
```

- Offline AppTest: **PASS**, empty startup, pending ambiguous-line review, and
  posted-result presentation. Each has the three original tabs; respectively
  4, 7 and 5 real dataframe renders, including a simulated selected history row.
  All **eight distinct dataframe call sites** rendered successfully. Approval
  stayed disabled for the unresolved draft. Tab/dataframe signatures also bind
  against the installed API. SQL readers use fictional in-memory fixtures;
  no actual posting, persisted resume or browser visual acceptance is claimed.
- Guards for pyodbc connection, socket connection, OpenAI construction, PyMuPDF
  document opening and subprocess creation all recorded **zero calls** during
  AppTest. Local dotenv loading was disabled. No source invoice was opened.
- Separate real Streamlit process: **PASS**, loopback port 18522 health and root
  HTTP **200**, then the owned process was stopped. Usage telemetry and dotenv
  loading were disabled; no browser session/upload was started. HTTP startup
  alone does not execute the app; the AppTest run above covers actual rendering.
- Initial smoke harness incorrectly named an uninstalled `pytesseract` guard;
  corrected to the actual subprocess/document boundaries. The next run exposed
  and led to the title fix above. A later call-site accounting assertion counted
  the mock wrapper frame rather than `app.py`; corrected that harness assertion.
  Final complete smoke passed. Neither harness correction changed production.
- CLI help passed without connecting. Final scoped syntax/API/schema comparison
  and whitespace checks passed. AppTest's expected bare-context warnings were
  present; there were no final app exceptions or UI errors in the fixture views.

### Database preparation and release outcome

Migration 004 is additive, creating `ReviewDrafts` and its status index; its DDL
matches the fresh schema. Inspected the version-4 snapshot, empty-only initialize,
explicit inspected legacy baseline, ordered migrations, transaction-owned schema
lock, version/DDL commit and unsupported-version guards. No SQL changes were
needed. The marker's basic probes do not prove full schema equivalence or real
locking/rollback. **No SQL connection, initialization or migration was executed.**

Added `docs/RELEASE_ACCEPTANCE.md` with explicit isolated server/database selection,
dotenv isolation, trusted encrypted Windows-auth commands, fresh provisioning/
initialize versus restored-legacy upgrade paths, repeat status/migrate, full
constraint/index inspection, before/after snapshots and the five requested
acceptance cases. Manual fault injection and races are labeled manual, not
represented as an existing automated acceptance runner. Updated handoff/checklist.

**Release decision: NO-GO.** Compatibility/startup blockers are fixed. Authorized
isolated SQL migration/rollback/concurrency, actual restart/resume and terminal
file/history recovery, complete live workflow, runtime grants/certificate and
the inherited shared identity/ingress and retention/backup gates remain pending.
No full suite, OCR evaluation, API request, production SQL, migration, deployment,
publication, commit, push, merge or release tag occurred.
