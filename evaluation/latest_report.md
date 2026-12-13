# Ten-invoice extraction evaluation

Run: 2026-12-13T12:36:37.739513+00:00 UTC
Model: `gpt-4o-mini`
RAG enabled: `False`
Read-only tools: find_supplier, find_product_by_barcode, find_supplier_product_code, find_product_by_exact_name, check_invoice_duplicate

The answer sheet was checked against the sample PDFs before model runs. Names ignore case, punctuation, and spacing; codes and dates use exact text; quantities and JOD amounts use Decimal equality. Missing and extra lines fail the complete-invoice check. A blank code or tax must remain null.
OCR visibility means the normalized answer appears as a contiguous phrase in extracted text. It is a quick coverage check, not character-level OCR accuracy.

Complete invoices correct: 6/10
Correct invoices eligible to post: 5
Correct invoices blocked by safety checks: 1
All scored fields correct: 219/225
Line counts correct: 10/10
Validation passed despite wrong fields: 4
Wrong invoices blocked by source checks: 4
Wrong invoices still eligible to post: 0
Extraction errors after retry: 0
OCR invoice numbers visible: 9/10
OCR product names visible: 32/33
Unreadable pages: 0

## Field accuracy

| Field | Correct | Accuracy |
| --- | ---: | ---: |
| supplier_name | 10/10 | 100.0% |
| invoice_number | 9/10 | 90.0% |
| invoice_date | 10/10 | 100.0% |
| subtotal | 10/10 | 100.0% |
| tax | 10/10 | 100.0% |
| total | 10/10 | 100.0% |
| product_name | 29/33 | 87.9% |
| supplier_sku | 32/33 | 97.0% |
| barcode | 33/33 | 100.0% |
| quantity | 33/33 | 100.0% |
| unit_purchase_cost | 33/33 | 100.0% |

## Interpretation

The field validator checks required values and arithmetic. The posting gate also compares the proposal with source text and, for scans, a second OCR pass. These checks reduce unsafe postings but are not proof that every printed value was read correctly. Model confidence is not treated as independent evidence.

This evaluation used extraction and read-only lookups only. It did not post invoices or update inventory. RAG was disabled for this run.

## Invoice details

### invoice_01_northstar_office_supply.pdf

OCR: PDF text extraction; line count 3/3; field validation issues 0; source issues 0.
- All scored fields matched.

### invoice_02_cedar_grove_foodservice.pdf

OCR: PDF text extraction; line count 4/4; field validation issues 0; source issues 0.
- All scored fields matched.

### invoice_03_blueline_cleaning.pdf

OCR: PDF text extraction; line count 3/3; field validation issues 0; source issues 1.
- Source check: numeric invoice date 05/11/2026 is ambiguous.
- All scored fields matched.

### invoice_04_atlas_hardware_trading.pdf

OCR: PDF text extraction; line count 4/4; field validation issues 0; source issues 0.
- All scored fields matched.

### invoice_05_valleypack_packaging.pdf

OCR: PDF text extraction; line count 3/3; field validation issues 0; source issues 0.
- All scored fields matched.

### invoice_06_skyline_electrical_scan.pdf

OCR: Tesseract OCR; line count 3/3; field validation issues 0; source issues 2.
- Source check: line 2 product name disagrees with the second OCR reading.
- Source check: line 3 product name disagrees with the second OCR reading.
- line 2 product_name: expected `LED Tube - 18 W, 120 cm`, got `LED Tube -18 W,120cm`

### invoice_07_petra_kitchen_scan.pdf

OCR: Tesseract OCR; line count 3/3; field validation issues 0; source issues 5.
- Source check: invoice number disagrees with the second OCR reading.
- Source check: numeric invoice date 09/11/2026 is ambiguous.
- Source check: line 1 product name omits or changes source row text.
- Source check: line 2 product name omits or changes source row text.
- Source check: line 3 product name omits or changes source row text.
- line 1 product_name: expected `Stainless Steel Spoon Set - 6 pcs`, got `Stainless Steel Spoon Set`
- line 2 product_name: expected `Food Storage Container - 1.2 L`, got `Food Storage Container`
- line 3 product_name: expected `Reusable Bottle - 750 ml`, got `Reusable Bottle`

### invoice_08_greenleaf_stationery_scan.pdf

OCR: Tesseract OCR; line count 4/4; field validation issues 0; source issues 2.
- Source check: invoice number disagrees with the second OCR reading.
- Source check: line 2 supplier SKU has an O/0 ambiguity.
- line 2 supplier_sku: expected `GL-MB01`, got `GL-MBO1`

### invoice_09_amman_safety_scan.pdf

OCR: Tesseract OCR; line count 3/3; field validation issues 0; source issues 1.
- Source check: invoice number contains an uncertain internal space.
- header invoice_number: expected `ASW-9086`, got `AS W-9086`

### invoice_10_sunrise_cafe_scan.pdf

OCR: Tesseract OCR; line count 3/3; field validation issues 0; source issues 0.
- All scored fields matched.
