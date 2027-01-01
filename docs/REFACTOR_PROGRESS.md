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
