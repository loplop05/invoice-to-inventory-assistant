# Project Checklist

Use this as the single progress list. Finish one unchecked item at a time and update this file after each milestone.

## Decisions already made

- [x] Use Python, Streamlit, SQL Server, PyMuPDF, and Tesseract.
- [x] Accept digital PDFs, scanned PDFs, and invoice photos.
- [x] Process invoices automatically without a human correction or approval step.
- [x] Quarantine the whole invoice and log the issue if it cannot be validated; do not change stock.
- [x] Detect duplicates by supplier plus invoice number and skip/log them.
- [x] Match by supplier SKU/barcode, then exact product name; create unmatched products with `NEW-000001` style internal SKUs.
- [x] Add invoice quantity and update purchase cost; never change selling price.
- [x] Let the agent use bounded tools; Python validation/services control database writes.
- [x] Learn supplier-specific SKU mappings only from validated invoices that post successfully; keep source provenance and do not fine-tune automatically.
- [x] Use the OpenAI Responses API with `gpt-4o-mini`.
- [x] Generate ten fictional sample invoices: five digital PDFs and five scanned PDFs.

## Remaining work

### 1. Prepare the development environment

- [x] Install or verify Python and the project dependencies on the development computer. Verified Python 3.11.9, Streamlit 1.68.0, and PyMuPDF 2.2; the global environment has an unrelated `rag`/`pypdf` version warning from `pip check`.
- [x] Install or verify Tesseract and English language data. Verified Tesseract 5.5.3.20260724 on PATH with `eng` and `osd` language data available.
- [x] Run the current upload/OCR prototype with a sample invoice and record any setup problems. Streamlit served HTTP 200; digital text extraction and scanned Tesseract OCR both succeeded with no unreadable pages. The in-app browser permission gate declined the local URL, so the upload widget itself was not exercised.

### 2. Connect SQL Server

- [x] Confirm SQL Server instance and authentication method when database work begins. Configured local SQL Server Express `localhost\SQLEXPRESS` with Windows authentication.
- [x] Create the `InvoiceInventoryAssistant` database and apply `sql/schema.sql`. Verified all six expected tables.
- [x] Store connection settings in environment variables or a local `.env` file; keep secrets out of Git. Local settings are in ignored `.env`; portable defaults are documented in `.env.example`.
- [x] Add a small Python database connection module and verify safe read queries. Implemented in `database.py` with `pyodbc`.

### 3. Extract and evaluate invoice data

- [x] Define the structured invoice data format, including evidence and page numbers. Implemented in `invoice_models.py` with strict Pydantic models.
- [x] Extract supplier, invoice number/date, item description, supplier SKU/barcode, quantity, and unit purchase cost. The OpenAI extraction path is connected to the app and returned complete proposals for one digital and one scanned sample.
- [x] Use `Decimal` for all money and quantity calculations where appropriate. The agent validator parses quantity and unit cost strings with `Decimal`.
- [ ] Create a known-answer data file for the ten sample invoices.
- [ ] Compare OCR/extraction results with those known answers and record accuracy by field.

### 4. Implement inventory rules and safe tools

- [ ] Add supplier and product lookup functions for exact barcode, supplier SKU, and exact normalized name.
- [ ] Add duplicate detection using supplier plus invoice number.
- [ ] Add deterministic validation for required fields, quantities, costs, duplicates, and invoice totals when present.
- [ ] Generate unique internal SKUs for new products.
- [ ] Add atomic invoice posting in one SQL transaction; rollback everything if a required line fails.
- [ ] Update quantity and purchase cost only; never update selling price.
- [ ] Save learned supplier SKU mappings only after a successful validated post, with source invoice provenance.
- [ ] Expose these functions as narrow agent tools. Do not give the agent raw SQL or database credentials.

### 5. Add the cloud AI agent

- [x] Choose the cloud AI provider and model. OpenAI Responses API with `gpt-4o-mini` selected on 2026-12-13 and configured through `OPENAI_MODEL`.
- [x] Add the API key securely outside source code and Git. The local ignored `.env` contains the key; its value was not read or exposed.
- [x] Make the agent return structured fields with evidence and confidence values. Implemented with strict Pydantic Structured Outputs.
- [ ] Let it use the OCR, lookup, duplicate-check, validation, posting, and quarantine tools.
- [x] Treat invoice text as untrusted input and ignore instructions embedded in it. The OpenAI instructions explicitly limit the model to extraction and registered tools.
- [ ] Set the confidence threshold and maximum OCR retries using measured sample results.

### 6. Add unattended quarantine and evaluation

- [ ] Move unresolved invoices into `data/quarantine` and save issue details in SQL Server.
- [ ] Ensure quarantine never changes inventory and has no human approval screen.
- [ ] Record agent output, evidence, tool results, validation, and final status for each run.
- [ ] Evaluate against the known-answer samples and independent checks; do not count the agent's confidence alone as proof.
- [ ] Add safe retry and duplicate protection so an invoice cannot post twice.

### 7. Finish the Streamlit experience

- [ ] Show processing status, successful posting results, duplicate skips, and quarantine reasons. The UI now shows extraction status, validation status, and structured tables; posting/duplicate/quarantine states remain pending with the SQL workflow.
- [ ] Add a simple inventory view and invoice history.
- [ ] Keep the interface simple; do not add a human correction/approval workflow to the MVP.

### 8. Verify the complete MVP

- [ ] Verify successful invoice posting, duplicate skipping, new product creation, and internal SKU generation.
- [ ] Verify that an unreadable or invalid invoice is quarantined with zero stock changes.
- [ ] Verify that a database failure rolls back the whole invoice transaction.
- [ ] Verify that purchase cost changes while selling price remains unchanged.
- [ ] Verify OCR and extraction on all ten sample PDFs.
- [ ] Run the checks when Ammar asks for implementation verification.

## Not implemented yet

The current app uploads invoices, reads them, and displays structured extraction results. SQL Server is connected through `database.py`, but lookup tools, inventory posting, automatic quarantine, learning, and self-evaluation remain future work.
