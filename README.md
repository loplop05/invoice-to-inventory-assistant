# Invoice-to-Inventory Assistant

A beginner-friendly MVP project using Python, Streamlit, and SQL Server.

## Current milestone

The current prototype provides a browser page for uploading English PDF and image invoices. It saves uploads under the data/inbox folder with a unique filename. It reads selectable PDF text directly and uses Tesseract OCR on scanned PDF pages and photos, then displays the raw text page by page.

Automatic agent tool use, product matching, stock updates, duplicate handling, evaluation history, and automatic quarantine are planned for following milestones. They are not implemented yet. No human correction or approval step is part of the agreed MVP. The sample_invoices folder contains ten fictional JOD invoices: five digital PDFs and five image-based scans.

## Project structure

- app.py — upload page and local file saving
- document_reader.py — digital PDF text extraction and Tesseract OCR
- AGENTS.md — Codex architecture, requirements, and coding rules
- AI_AGENT_SCOPE.md — proposed AI agent capabilities and boundaries
- sql/schema.sql — proposed SQL Server tables
- data/inbox — uploaded files waiting for processing
- data/quarantine — invoices the agent could not safely process automatically
- data/processed — files successfully processed
- sample_invoices — ten fictional English invoices for OCR practice
- requirements.txt — Python packages

## Run the upload milestone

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

## SQL Server schema

Create a database named InvoiceInventoryAssistant in SQL Server Management Studio, select that database, and run sql/schema.sql once.

The schema keeps the generated internal SKU separate from supplier SKUs and barcodes. It also stores invoice lines, duplicate references, and processing issues. The app does not connect to SQL Server yet; database connectivity is a later milestone.

## Planned milestones

1. Upload, save, and read invoice text.
2. Connect to SQL Server and create/read inventory records.
3. Extract invoice headers and line items from the raw text.
4. Match products, generate internal SKUs for new products, and detect duplicates.
5. Apply stock updates and purchase costs safely.
6. Add the bounded agent tools, independent validation, and atomic posting service.
7. Automatically quarantine whole invoices that fail validation, then record run history for self-evaluation.
8. Choose and add a safe learning method after the validation approach is defined.
