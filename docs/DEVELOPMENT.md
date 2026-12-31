# Reproducible development and offline checks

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

`requirements.txt` pins all six existing direct dependencies and automatically
loads `constraints.txt` to pin their transitive dependencies. The snapshot came
from installed package metadata on 2027-01-01, rather than an unrelated global
`pip freeze`. The global installation had Pillow 13.0.0, incompatible with
Streamlit 1.52.2's `pillow<13` requirement. The snapshot instead uses Pillow 12.3.0,
a release confirmed available through pip. The isolated install does not modify
the global environment. Revisit direct and transitive pins together when updating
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

Only run checks when authorized by Ammar, as required by `AGENTS.md`. Phase 1
explicitly authorizes this suite:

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
.\.venv\Scripts\python.exe -m streamlit run app.py
```
