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
- [x] Integrate the optional Public-RAG API as a read-only agent context tool. Configure `RAG_BASE_URL` and enable it only when the separate RAG server is running.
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
- [x] Integrate the optional Public-RAG API before evaluation work. The client and bounded `retrieve_supplier_context` tool are implemented in `rag_client.py`; the local service is not running yet.
- [x] Create a known-answer data file for the ten sample invoices. `evaluation/known_answers.json` records the headers, totals, and 33 item rows checked against the sample PDFs; every line sum matches its subtotal.
- [ ] Compare OCR/extraction results with those known answers and record accuracy by field.

### 4. Implement inventory rules and safe tools

- [x] Add supplier and product lookup functions for exact barcode, supplier SKU, and exact normalized name. Implemented as parameterized read-only services in `inventory_lookup.py`.
- [x] Add duplicate detection using supplier plus invoice number. `inventory_lookup.py` now performs a parameterized read check, returns the existing invoice metadata, and supports excluding the current invoice row; transaction-level duplicate protection remains part of atomic posting.
- [x] Add deterministic validation for required fields, quantities, costs, duplicates, and invoice totals when present. `invoice_models.py` now validates these independently of model confidence, including line/subtotal and subtotal-plus-tax checks within one cent when the relevant totals are present.
- [x] Generate unique internal SKUs for new products. `inventory_service.py` consumes the SQL Server `dbo.InternalSkuSequence`; `invoice_posting.py` calls it before inserting unmatched products.
- [x] Add atomic invoice posting in one SQL transaction; rollback everything if a required line fails. Implemented in `invoice_posting.py` and called by the Streamlit workflow; direct model-callable action tooling remains pending.
- [x] Update quantity and purchase cost only; never update selling price. The posting `UPDATE` changes only `QuantityOnHand` and `PurchaseCost`.
- [x] Save learned supplier SKU mappings only after a successful validated post, with source invoice provenance. The posting transaction writes `SourceInvoiceId`, and rollback removes the mapping if any later line fails.
- [x] Expose supplier/product/duplicate lookups as narrow read-only agent tools. `agent_tools.py` gives the model only parameterized application functions; it receives no raw SQL or database credentials.
- [ ] Expose deterministic validation, posting, and quarantine as direct controlled agent tools. The app-side workflow already invokes the deterministic services, and posting revalidates the complete proposal before any write.

### 5. Add the cloud AI agent

- [x] Choose the cloud AI provider and model. OpenAI Responses API with `gpt-4o-mini` selected on 2026-12-13 and configured through `OPENAI_MODEL`.
- [x] Add the API key securely outside source code and Git. The local ignored `.env` contains the key; its value was not read or exposed.
- [x] Make the agent return structured fields with evidence and confidence values. Implemented with strict Pydantic Structured Outputs.
- [ ] Let it use the OCR, lookup, duplicate-check, validation, posting, and quarantine tools.
- [x] Treat invoice text as untrusted input and ignore instructions embedded in it. The OpenAI instructions explicitly limit the model to extraction and registered tools.
- [ ] Set the confidence threshold and maximum OCR retries using measured sample results.

### 6. Add unattended quarantine and evaluation

- [x] Move unresolved invoices into `data/quarantine` and save issue details in SQL Server. Implemented in `invoice_quarantine.py` and called by the automatic workflow.
- [x] Ensure quarantine never changes inventory and has no human approval screen. The service only writes invoice/issue records and restores both file/database state on failure.
- [x] Record agent output, evidence, tool results, validation, and final status for each run. `agent_run_history.py` persists these fields in `dbo.AgentRuns`, and the automatic workflow records terminal outcomes.
- [ ] Evaluate against the known-answer samples and independent checks; do not count the agent's confidence alone as proof.
- [ ] Add safe retry and duplicate protection so an invoice cannot post twice.

### 7. Finish the Streamlit experience

- [x] Show processing status, successful posting results, duplicate skips, and quarantine reasons. The automatic workflow now reports these terminal outcomes in the Streamlit page.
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

The current app uploads invoices, reads them, and runs the controlled post-or-quarantine workflow with structured results. SQL Server is connected through `database.py`; lookup, duplicate detection, internal SKU generation, atomic posting, quarantine, and run history are implemented. Evaluation, inventory/history views, direct model-callable action tools, and runtime verification remain future work.
