# Invoice-to-Inventory Assistant

A beginner-friendly MVP project using Python, Streamlit, and SQL Server.

## Current implementation

The Streamlit app accepts English PDFs and invoice photos, saves each upload under `data/inbox`, reads selectable PDF text, and uses Tesseract OCR for scanned pages. The OpenAI Responses API extracts invoice fields with source evidence. The Invoice Agent Workbench shows invoice details and source text beside the line review, performs read-only SQL catalog and duplicate lookups, and lets the reviewer resolve uncertain matches.

Inventory changes require the explicit **Approve and post invoice** action. Reviewers can select an existing catalog item or explicitly request a new product for an unmatched line. Python revalidates the complete invoice and posts it atomically; duplicates are skipped and recorded, and invalid or unreadable invoices can be quarantined without stock changes. SQL-backed review drafts restore evidence and product choices without another extraction; transient activity and active clients remain session-only. Migration 004 is implemented but unapplied and not yet verified against SQL Server. The `sample_invoices` folder contains ten fictional JOD invoices.

## Project structure

- `app.py` - Streamlit entry point and workbench.
- `invoice_app/invoice_review.py` - typed active review state, reading/extraction retries, mapping choices, readiness and reviewer actions, without Streamlit rendering.
- `invoice_app/inventory_lookup.py` - read-only SQL lookups and the shared pure matching policy; posting independently reloads catalog facts under transaction locks.
- `invoice_app/` - OCR, extraction, validation, database, inventory, and posting modules.
- `docs/` - project handoff, checklist, AI scope, and startup guide.
- `evaluation/` - known answers, evaluation script, and saved reports.
- `sample_invoices/` - fictional sample PDFs and notes; scan images are in `source_images/`.
- `sql/` - SQL Server schema and migrations.
- `data/inbox`, `data/processed`, and `data/quarantine` - local invoice working folders.
- `requirements.txt` and `.env.example` - Python dependencies and portable settings.

## Run locally

1. Install Python 3.11 (Windows x64 is the verified Phase 1 setup).
2. Open a terminal in this project folder.
3. Create a virtual environment with: python -m venv .venv
4. Activate it. In Windows PowerShell, run: .venv\Scripts\Activate.ps1
5. Install pinned Python packages with: python -m pip install -r requirements.txt
6. Install Tesseract OCR and its English language data. The Tesseract installation guide links to the Windows installers and explains how to add Tesseract to PATH.
7. Close and reopen PowerShell, then check Tesseract with: tesseract --version
8. Start the app with: streamlit run app.py
9. Open the local address printed in the terminal and upload a sample invoice.

Tesseract is a separate computer program; installing the Python packages alone is not enough. Windows setup guidance is available at https://github.com/tesseract-ocr/tessdoc/blob/main/Installation.md.

Uploaded files are local working data and are ignored by Git.

See [the development guide](docs/DEVELOPMENT.md) for the dependency snapshot,
ODBC/Tesseract prerequisites, and the offline `unittest` command. See
[refactor progress](docs/REFACTOR_PROGRESS.md) for exact verification and limitations.

## SQL Server

Configure the connection in a local `.env` file using `.env.example`; do not commit credentials. `sql/schema.sql` defines the inventory, invoices, line items, issues, and run history. The app uses parameterized read queries and the controlled posting service owns SQL writes. Internal SKUs stay separate from supplier codes and barcodes.

## Remaining work

- Run a live Streamlit review and posting check when Ammar requests implementation verification.
- Verify migration 004, SQL concurrency/recovery and live restart/resume in an authorized isolated environment. See [operations](docs/PHASE4_OPERATIONS.md); external sharing remains disabled pending trusted identity, ingress and permissions. Retention/backup policy remains unresolved.
- Add a catalog-master correction flow for supplier SKU/barcode conflicts; the current workbench blocks those conflicts and explains that the catalog identifiers need correction.
