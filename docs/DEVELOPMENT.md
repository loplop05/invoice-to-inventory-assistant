# Reproducible development and offline checks

The extraction dependency is `pydantic-ai-slim[openai,retries]==1.107.8` (MIT).
Its published requirements support Python 3.11 and the retained OpenAI 2.54.0 /
Pydantic 2.14.1 pins. Only the OpenAI and retry extras are installed; new
transitive packages are pinned in `constraints.txt`. Install using the existing
commands below. The framework owns typed tool schemas, invocation and proposal
validation. See [agent scope](AI_AGENT_SCOPE.md#framework-and-limits) for request,
retry, privacy and timeout behavior. No model/provider environment setting changed.
Upstream references: [release metadata](https://pypi.org/project/pydantic-ai-slim/1.107.8/),
[OpenAI Responses](https://ai.pydantic.dev/models/openai/),
[capability hooks](https://ai.pydantic.dev/api/capabilities/),
[usage limits](https://ai.pydantic.dev/api/usage/).

`tests/test_agent.py` now runs the actual framework using local `FunctionModel`
responses and an in-memory HTTP transport for the real OpenAI Responses adapter.
The composition/evaluation/durable-review/resource tests use the same typed tools.
Windows creates a private socket pair while starting an event loop, so the offline
harness constructs its loop first and then guards all model/tool execution against
network, SQL, OCR and document access. It also guards unexpected AsyncOpenAI client
creation and ignored `.env` loading. These checks establish no live model, OCR,
RAG, SQL or browser acceptance; current evidence belongs in `REFACTOR_V2.md`.

V2 storage setup is documented in [README](../README.md#local-inventory-sources).
The default requirements now include `filelock`; `pyodbc` is optional through
`requirements-sqlserver.txt`, and Excel uses `requirements-excel.txt` (openpyxl,
defusedxml and constrained et-xmlfile). Nothing was installed or connected in V2
Phase 2. The dependency observations below describe the historical V1 setup.
Before any separately authorized regression run, install both optional requirement
files so the existing SQL mocks and new Excel contracts can import their packages.
The CI configuration now does this too; it has not been run in this phase.
New local-source contracts in `tests/test_posting.py` use disposable SQLite/JSON/
Excel files and fictional proposals, with source/OCR/API access replaced. They
cover posting, duplicates, rollback, price preservation, recovery, quarantine,
source binding and file conflicts; they are authored and **unrun**. Case-policy
coverage now includes mixed-case duplicate/SKU/barcode matches across all local
adapters, literal identifier preservation, scoped collision failures and locked
SQL-fact collision checks. Existing recording fixtures were adjusted to the new
read shapes. No test was run while completing this policy. These checks do not
establish OCR correctness, SQL Server locking or native browser acceptance.

The Phase 1 supported setup is **Windows x64, CPython 3.11**. The local check uses
3.11.8; CI requests that same patch release. Other platforms and Python versions
have not been verified. Keep this app as one Python/Streamlit application.

## Install

Run these commands from the repository root in PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

`requirements.txt` pins the direct dependencies and automatically
loads `constraints.txt` to pin their transitive dependencies. The snapshot came
from installed package metadata on 2027-01-01, rather than an unrelated global
`pip freeze`. The global installation had Pillow 13.0.0, incompatible with
Streamlit 1.52.2's `pillow<13` requirement. The snapshot instead uses Pillow 12.3.0,
a release confirmed available through pip. The isolated install does not modify
the global environment. Phase 6 declares Pillow explicitly because the reader
directly imports it for photo validation; its existing constrained version is
unchanged, and no new installed package is introduced. Revisit direct and transitive pins together when updating
dependencies; these version pins are not an artifact hash lock.

Copy `.env.example` to a local `.env` only for running the application. Set
`OPENAI_MODEL` to the already selected `gpt-4o-mini` (or the configured approved
model) and supply the API key there. SQL settings stay local too. Keep `.env`,
`.venv`, and local invoices out of Git. Offline checks need no `.env` or secrets.

## Programs installed separately

- **Tesseract OCR 5.x**, on PATH, with English `eng` language data. The reader
  invokes `tesseract` directly; no extra Python OCR wrapper is required. Check
  `tesseract --version` and `tesseract --list-langs` after installation. The
  handoff previously recorded 5.5.3.20260724 with `eng`/`osd`; that is historical.
  On 2027-01-01 this shell could not find Tesseract, so its current installed
  version and language data were not verified. OCR remains unavailable here
  until PATH/installation is corrected. No OCR evaluation was run in Phase 1.
- **SQL Server** and **Microsoft ODBC Driver 18 for SQL Server**, matching
  `SQL_DRIVER` in `.env.example`. `pyodbc` does not install either program.
  `pyodbc.drivers()` listed Driver 18 on this computer; the driver patch version,
  server availability, authentication, and connectivity were not checked. The
  previously configured Express instance and migrations remain untouched.

Neither prerequisite is needed for offline tests: tests replace database
connections and document/OCR access with mocks. Installing Python packages alone
does not make live OCR or SQL posting ready.

## Run the focused offline suite

Only run checks when authorized by Ammar in the current chat, as required by
`AGENTS.md`. Historical V1 authorization does not authorize another run:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
```

The suite uses standard-library `unittest` and fictional text fixtures. It checks
structured validation, representative source rules, fake Responses API errors and
bounded tool calls, deterministic duplicate/mapping choices, and Python's posting
transaction contract. Guards reject real network/database connections, document
opening, OCR subprocesses, and unexpected OpenAI client creation. Tests do not
load a developer's `.env`, touch local invoices, or run `evaluation/evaluate_samples.py`.

Mock transaction checks assert one commit on success and rollback on failure;
they do not prove SQL Server isolation, concurrent duplicate protection, or actual
database rollback. Source tests supply text, so they do not measure OCR accuracy.
The Streamlit review UI and paid API integration are outside this suite.

`.github/workflows/offline-checks.yml` runs the same suite plus installation,
dependency consistency, and direct-package import checks on Windows with no
secrets, SQL service, or OCR.
The workflow is committed configuration; a hosted CI run is only verified after
GitHub actually runs it. Running the application remains:

```powershell
.\.venv\Scripts\python.exe app.py
```

## Phase 2 extraction and evaluation

`invoice_app.invoice_agent.build_invoice_agent(path, reading)` is the single shared
factory for the workbench and evaluation. It registers a file-bound OCR retry for
scanned invoices and advisory Public-RAG only when `RAG_ENABLED=true`. It does not
inspect SQL configuration or register catalog, duplicate, posting, or quarantine
tools. `invoice_app.inventory_lookup.check_invoice_catalog` runs review matching in Python.
It caches identical SQL reads within one catalog pass; a reviewer-requested refresh
starts fresh. Approval still rechecks the database in the posting transaction.

Phase 5 merged the former `agent_tools.py` responsibilities into these owners;
there is no forwarding compatibility module. Catalog checks now return the small
`CatalogCheck` / `ProductMatch` dataclasses and reviewer search returns
`CatalogProduct`, all defined beside the existing models in `invoice_models.py`.
Only UI table construction uses display labels. Evaluation converts catalog
dataclasses to dictionaries at its JSON boundary; CLI flags, saved eligibility
fields and report behavior remain. Existing individual lookup dictionaries,
`InvoiceApproval`, posting/workflow signatures and durable snapshot version 1
remain unchanged.

`invoice_review.py` owns active `ReviewState`, upload registration, reading and
extraction retries, catalog refresh, reviewer choices, readiness and terminal
actions. It imports no Streamlit renderer and needs no session-state facade.
An optional context factory provides the existing progress spinners; ordinary
callers use a no-op context. SQL `review_drafts.py` remains lifecycle authority;
active clients/events are not persisted or treated as resumed approval.
`app.py` now starts NiceGUI on `127.0.0.1:8080`. `invoice_app/ui/workbench.py`
and `pages.py` compose the existing services into four views. Each page owns its
review/source/action lock. Worker calls explicitly enter the source and permission
contexts; no global environment mutation selects a source. Field corrections go
through `invoice_review.correct_review`, preserve raw extraction/source evidence,
clear choices and revalidate. Posting independently checks the actual file and
current stored draft. The retained previous renderer is started only with
`python -m streamlit run invoice_app/ui/streamlit_fallback.py --server.address 127.0.0.1`.
Remove that fallback/dependency only after authorized replacement acceptance.
NiceGUI 4.2.0 and its resolved dependencies are pinned in the existing files;
AnyIO 4.14.2 is required by this NiceGUI release. Installation and metadata/syntax
checks alone do not establish UI acceptance. Ammar subsequently authorized focused
Phase 5 verification: 64 checks passed with the command below, and all four views
were exercised in a loopback browser with disposable fixtures and paid/SQL Server
connections blocked. Consult the V2 tracker for exact evidence and limits.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_review tests.test_phase4 tests.test_extraction_flow tests.test_approval_workflow -q
```
`match_products` and `apply_product_choice` are the canonical pure decision
functions. Posting supplies fresh locked facts, then retains its independent
active-product, barcode, duplicate, source and durable-draft checks before writes.

The historical V1 Phase 5 focused command (not a full-suite run) was:

```powershell
.\tmp\phase1-venv\Scripts\python.exe -m unittest tests.test_review tests.test_extraction_flow tests.test_posting tests.test_approval_workflow tests.test_phase4 tests.test_evaluation -v
```

See `REFACTOR_PROGRESS.md` for the one fixture correction and affected follow-ups.
These checks use fakes; they do not exercise real SQL, paid APIs, OCR or live UI.

The extraction adapter has independent positive limits, configurable in `.env`:

| Setting | Default | Counts |
| --- | --- | --- |
| `OPENAI_MAX_MODEL_CALLS` | 10 | Every Responses request, including failures and the one allowed retry. |
| `OPENAI_MAX_TOOL_ROUNDS` | 8 | Tool-bearing response batches allowed before the final proposal. |
| `OPENAI_MAX_TOOL_CALLS` | 16 | Accepted tool requests across all batches, including cached repeats. An oversized batch is rejected before executing it. |

An identical tool name/JSON-argument pair reuses its earlier success or failure.
If an entire batch repeats requests already seen in that extraction, extraction
stops with a clear no-progress error. The workbench retains its per-invoice agent
across an explicit extraction retry so repeated OCR requests reuse the original
outcome and timestamps. OCR independently limits each scanned page to one extra
450-DPI / PSM 6 attempt, even if that attempt fails. Numeric confidence never grants
posting permission. Raw and normalized strict Pydantic proposals are retained.

Run the Phase 2 checks only when authorized:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_agent tests.test_extraction_flow tests.test_evaluation -v
```

Evaluation still requires separate authorization for real OCR, model, or SQL work.
No sample evaluation was run during Phase 2. Future authorized runs use the same
factory separately for each invoice. `--check-catalog` explicitly opts into read-only
SQL observations; the default does not contact SQL. No evaluation path approves or
posts an invoice. Reports separate known-answer correctness, field validation,
source eligibility, observed catalog match readiness, and unobserved posting
eligibility. Model/tool counts, retry counts, cache hits, full tool outcomes, and
timestamps are retained even when extraction fails. Handler execution counts are
distinct from model tool requests; they are not counts of inventory writes.

The harness writes new `results.json` / `report.md` files in a unique
`evaluation/runs/<UTC timestamp>/` directory. An explicit `--output-dir` must not
already exist. `evaluation/latest_report.md`, `latest_results.json`, and the known
answers remain historical artifacts. `--rescore-only --input-results <path>` writes
a new report using saved proposals and observations, without OCR/API/SQL calls;
retained observations are labeled historical. The superseded `--retry-failed` pass
was removed: the adapter owns the single shared failure retry, as in the workbench.

## Final Phase 6 implementation and checks

The app remains one modular Streamlit/Python application. Read-only catalog review
batches every required name fallback into one streaming active-catalog read.
Posting lazily loads the needed name candidates once under its own UPDLOCK /
HOLDLOCK transaction and adds products created by earlier lines. NFKC/casefold/
ASCII-token normalization remains in Python, with all ambiguous candidates kept.
There is still one O(catalog) scan when names are needed; an indexed normalized
column was not justified without evidence and a safe catalog-write/backfill path.
Identifier, duplicate, active-product and barcode rechecks remain independent SQL
reads, and stock changes remain SQL deltas inside the same transaction. No
workbench cache or copied quantity authorizes a write.

Source validation starts from fresh file bytes, with bounded SHA-256 checks before
and after. Within that check only, the 350-DPI pass reuses native PDF-text pages;
every scanned page still receives a separate 300-DPI and 350-DPI OCR observation.
Persisted readings and model OCR retries cannot replace source corroboration.
The per-OCR-process timeout remains 30 seconds. A cooperative 600-second document
deadline (20 pages × 30 seconds) checks progress and caps the next OCR timeout to
the remaining time. File/page/pixel/text/request/tool ceilings remain. Native
PyMuPDF/Pillow decoding is not an interruptible parser sandbox; no hard native
decoder wall-time guarantee is claimed.

Optional RAG configuration and manual ordered SQL setup are documented in
[README](../README.md) and [operations](PHASE4_OPERATIONS.md). RAG's 1–30 second
timeout is the urllib network timeout, not a whole-process deadline. It has no
automatic retry, and byte/context/question/item/tool-call caps still apply.

The Phase 6 request authorized this **focused offline run once**, followed only
by affected fixes/checks:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_phase6 tests.test_posting tests.test_validation tests.test_extraction_flow tests.test_phase4 -v
```

See [progress](REFACTOR_PROGRESS.md) for actual commands, fixture corrections and
operation counts. The temporary count experiment additionally loads just three
posting functions from the starting Git version into a fake-only fixture; it
does not run historical code on SQL. Offline test fakes and ordinary Python
entry points remain directly runnable without a database, invoice or API key.
Live SQL/schema commands, external RAG, OCR/LLM evaluation and a complete UI flow
remain **NOT VERIFIED** and require separate isolated authorization. The previous
full-suite command is for future explicitly authorized regressions, not an
instruction to rerun the full suite during this phase.
