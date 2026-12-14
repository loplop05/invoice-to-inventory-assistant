# Invoice-to-Inventory Assistant

A beginner-friendly MVP project using Python, Streamlit, and SQL Server.

## Current implementation

The Streamlit app accepts English PDFs and invoice photos, saves each upload under `data/inbox`, reads selectable PDF text, and uses Tesseract OCR for scanned pages. The OpenAI Responses API extracts invoice fields with source evidence. The Invoice Agent Workbench shows invoice details and source text beside the line review, performs read-only SQL catalog and duplicate lookups, and lets the reviewer resolve uncertain matches.

Inventory changes require the explicit **Approve and post invoice** action. Reviewers can select an existing catalog item or explicitly request a new product for an unmatched line. Python revalidates the complete invoice and posts it atomically; duplicates are skipped and recorded, and invalid or unreadable invoices can be quarantined without stock changes. The result uses the backend status and SQL invoice-line details. Review drafts and live reviewer activity are held in the current Streamlit session; they are not yet durable across browser restarts. The `sample_invoices` folder contains ten fictional JOD invoices.

## Project structure

- app.py — Invoice Agent Workbench, upload/review flow, and inventory/history views
- document_reader.py — digital PDF text extraction and Tesseract OCR
- invoice_agent.py — structured OpenAI extraction and recorded tool-call results
- invoice_workflow.py / invoice_posting.py — approval workflow and atomic SQL posting
- inventory_views.py — inventory, invoice history, and bounded catalog search
- AGENTS.md — Codex architecture, requirements, and coding rules
- AI_AGENT_SCOPE.md — proposed AI agent capabilities and boundaries
- sql/schema.sql — SQL Server tables and posting safeguards
- data/inbox — uploaded files waiting for processing
- data/quarantine — invoices that failed processing or were explicitly quarantined during review
- data/processed — files successfully processed
- sample_invoices — ten fictional English invoices for OCR practice
- requirements.txt — Python packages

## Run locally

1. Install Python.
2. Open a terminal in this project folder.
3. Create a virtual environment with: python -m venv .venv
4. Activate it. In Windows PowerShell, run: .venv\\Scripts\\Activate.ps1
5. Install Python packages with: pip install -r requirements.txt
6. Install Tesseract OCR and its English language data. The Tesseract installation guide links to the Windows installers and explains how to add Tesseract to PATH.
7. Close and reopen PowerShell, then check Tesseract with: tesseract --version
8. Start the app with: streamlit run app.py
9. Open the local address printed in the terminal and upload a sample invoice.

Tesseract is a separate computer program; installing the Python packages alone is not enough. Windows setup guidance is available at https://github.com/tesseract-ocr/tessdoc/blob/main/Installation.md.

Uploaded files are local working data and are ignored by Git.

## SQL Server

Configure the connection in a local `.env` file using `.env.example`; do not commit credentials. `sql/schema.sql` defines the inventory, invoices, line items, issues, and run history. The app uses parameterized read queries and the controlled posting service owns SQL writes. Internal SKUs stay separate from supplier codes and barcodes.

## Remaining work

- Run a live Streamlit review and posting check when Ammar requests implementation verification.
- Add durable pending-review drafts and a persisted activity feed if the workbench must survive browser restarts or support multiple reviewers resuming the same invoice.
- Add a catalog-master correction flow for supplier SKU/barcode conflicts; the current workbench blocks those conflicts and explains that the catalog identifiers need correction.
