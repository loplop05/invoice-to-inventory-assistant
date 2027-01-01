"""Protect existing field, decimal, evidence, and source rules without OCR."""

from unittest.mock import patch

from pydantic import ValidationError

from invoice_app.document_reader import DocumentReadError, PageReading
from invoice_app.invoice_models import (
    InvoiceProposal, normalize_invoice_codes, validate_invoice_proposal,
)
from invoice_app.source_validation import validate_source_file, validate_source_reading
from tests.helpers import OfflineTestCase, SOURCE_TEXT, field, proposal, reading


class StructuredValidationTests(OfflineTestCase):
    def test_valid_decimal_arithmetic_and_absent_optional_codes(self):
        draft = proposal()
        draft.items[0].supplier_sku = field(None)
        self.assertEqual(validate_invoice_proposal(draft), [])
        draft.items[0].quantity.confidence = 0.01
        self.assertEqual(validate_invoice_proposal(draft), [])

    def test_extra_model_fields_are_rejected(self):
        data = proposal().model_dump()
        data["post_inventory"] = True
        with self.assertRaises(ValidationError):
            InvoiceProposal.model_validate(data)

    def test_required_values_evidence_pages_and_decimal_bounds(self):
        cases = [
            ("supplier_name", "value", "", "supplier name is missing"),
            ("invoice_number", "evidence", "", "no source evidence"),
            ("invoice_number", "page", 0, "no valid source page"),
            ("invoice_date", "value", "04/11/2026", "ISO format"),
            ("quantity", "value", "0", "quantity must be positive"),
            ("quantity", "value", "three", "not a valid decimal"),
            ("quantity", "value", "NaN", "not a valid decimal"),
            ("unit_purchase_cost", "value", "Infinity", "not a valid decimal"),
            ("quantity", "value", "1.2345", "stored exactly"),
            ("quantity", "value", "1000000000000000", "stored exactly"),
            ("unit_purchase_cost", "value", "0.00001", "stored exactly"),
            ("unit_purchase_cost", "value", "-0.01", "cannot be negative"),
            ("quantity", "confidence", 1.1, "confidence outside"),
        ]
        for name, attribute, value, expected in cases:
            with self.subTest(name=name, attribute=attribute):
                draft = proposal()
                owner = draft.items[0] if name in {"quantity", "unit_purchase_cost"} else draft
                setattr(getattr(owner, name), attribute, value)
                self.assertIn(expected, "; ".join(validate_invoice_proposal(draft)))

    def test_line_numbers_empty_invoice_and_agent_issues(self):
        draft = proposal()
        draft.items.append(draft.items[0].model_copy(deep=True))
        self.assertIn("line number 1 is repeated.", validate_invoice_proposal(draft))
        draft.items = []
        draft.issues = ["unclear header"]
        issues = validate_invoice_proposal(draft)
        self.assertIn("invoice has no line items.", issues)
        self.assertIn("Agent reported: unclear header", issues)

    def test_totals_have_one_cent_tolerance(self):
        draft = proposal()
        draft.subtotal = field("0.31")
        self.assertEqual(validate_invoice_proposal(draft), [])
        draft.subtotal = field("0.32")
        self.assertIn("line amounts do not match", "; ".join(validate_invoice_proposal(draft)))
        draft = proposal()
        draft.total = field("0.34")
        self.assertIn("subtotal plus tax", "; ".join(validate_invoice_proposal(draft)))

    def test_duplicate_lookup_is_a_validation_issue(self):
        draft = proposal()
        self.assertEqual(validate_invoice_proposal(draft, {"is_duplicate": False}), [])
        issues = validate_invoice_proposal(draft, {
            "is_duplicate": True, "existing_invoice": {"invoice_id": 9, "invoice_number": "INV-42"},
        })
        self.assertIn("duplicate of existing invoice 9", issues[0])

    def test_ean_normalization_preserves_raw_proposal_and_evidence(self):
        draft = proposal()
        draft.items[0].supplier_sku = field("4006381333931")
        normalized = normalize_invoice_codes(draft)
        self.assertEqual(normalized.items[0].barcode, draft.items[0].supplier_sku)
        self.assertIsNone(normalized.items[0].supplier_sku.value)
        self.assertEqual(draft.items[0].supplier_sku.value, "4006381333931")
        draft.items[0].supplier_sku = field("4006381333932")
        self.assertIsNone(normalize_invoice_codes(draft).items[0].barcode.value)


class SourceValidationTests(OfflineTestCase):
    def test_supported_source_and_corroboration(self):
        self.assertEqual(validate_source_reading(proposal(), reading(), reading()), [])

    def sample_layout(self):
        return SOURCE_TEXT.replace("PEN-1", "Bill To: Sample Inventory Store Currency: JOD\n"
            "Supplier Code Product Description Qty Unit Price Line Total\nPEN-1", 1).replace(
            "Subtotal 0.30", "Subtotal (JOD): 0.30").replace("Tax 0.02", "Tax (JOD): 0.02").replace(
            "Total 0.32", "Total Due (JOD): 0.32") + (
            "\nPayment terms: 30 days from invoice date.\nSAMPLE - FICTIONAL DATA - NOT FOR PAYMENT")

    def test_existing_fictional_sample_layout_checks_both_readings(self):
        source = reading(self.sample_layout())
        self.assertEqual(validate_source_reading(proposal(), source, source), [])

    def test_sample_labels_do_not_hide_extra_rows_or_wrong_totals(self):
        for text in (
            self.sample_layout().replace("Subtotal (JOD)", "INK-2 Black Ink 2 1.00 2.00\nSubtotal (JOD)"),
            self.sample_layout().replace("Total Due (JOD): 0.32", "Total Due (JOD): 0.50"),
            self.sample_layout() + "\nINK-2 Black Ink 2 1.00 2.00",
            self.sample_layout().replace("PEN-1 Blue Pen", "Bill To: Fake Currency: JOD\nPEN-1 Blue Pen"),
            self.sample_layout().replace("Payment terms: 30 days from invoice date.", "Payment terms: discount 2.00"),
        ):
            with self.subTest(text=text):
                self.assertTrue(validate_source_reading(proposal(), reading(text)))

    def test_ambiguous_and_conflicting_printed_dates(self):
        for printed, expected in [
            ("05/11/2026", "ambiguous"), ("2026/11/05", "does not agree"),
            ("2026/11/04 or 2026/11/05", "more than one printed value"),
        ]:
            with self.subTest(printed=printed):
                source = reading(SOURCE_TEXT.replace("2026/11/04", printed))
                self.assertIn(expected, "; ".join(validate_source_reading(proposal(), source)))

    def test_row_local_checks_and_ocr_disagreement(self):
        cases = [
            ("PEN-1 Blue Pen 4 0.10 0.40", "quantity or cost disagrees"),
            ("PEN-1 Blue Pen Fine Tip 3 0.10 0.30", "omits or changes source row text"),
            ("PEN-2 Blue Pen 3 0.10 0.30", "supplier SKU is not on the product row"),
        ]
        for row, expected in cases:
            with self.subTest(row=row):
                source = reading(SOURCE_TEXT.replace("PEN-1 Blue Pen 3 0.10 0.30", row))
                self.assertIn(expected, "; ".join(validate_source_reading(proposal(), source)))
        alternate = reading(SOURCE_TEXT.replace("Blue Pen", "Black Pen"))
        self.assertIn("second OCR reading", "; ".join(
            validate_source_reading(proposal(), reading(), alternate)
        ))

    def test_uncertain_identifiers_placeholders_and_missing_pages(self):
        for name, value, expected in [
            ("invoice_number", "INV 42", "uncertain internal space"),
            ("invoice_number", "42", "not confirmed by source text"),
            ("supplier_sku", "N/A", "blank-code placeholder"),
            ("supplier_sku", "PENO1", "O/0 ambiguity"),
        ]:
            with self.subTest(name=name):
                draft = proposal()
                owner = draft if name == "invoice_number" else draft.items[0]
                setattr(owner, name, field(value))
                self.assertIn(expected, "; ".join(validate_source_reading(draft, reading())))
        draft = proposal()
        draft.supplier_name.page = 2
        self.assertIn("supplier name has no source page in the file.",
                      validate_source_reading(draft, reading()))
        self.assertIn("have no readable text", "; ".join(
            validate_source_reading(proposal(), reading(""))
        ))

    def test_file_gate_uses_second_reading_only_for_scans(self):
        for scanned, expected_calls in [(False, 1), (True, 2)]:
            with self.subTest(scanned=scanned), patch(
                "invoice_app.source_validation.read_invoice", return_value=reading(scanned=scanned),
            ) as reader, patch("invoice_app.source_validation.source_file_hash", return_value="unchanged"):
                self.assertEqual(validate_source_file(proposal(), "fictional.pdf"), [])
                self.assertEqual(reader.call_count, expected_calls)
                if scanned:
                    reader.assert_called_with("fictional.pdf", ocr_dpi=350, ocr_psm=4,
                                              _primary_reading=reader.return_value)

    def test_unreadable_source_becomes_a_blocking_issue(self):
        with patch("invoice_app.source_validation.read_invoice", side_effect=DocumentReadError("unreadable")), \
                patch("invoice_app.source_validation.source_file_hash", return_value="unchanged"):
            self.assertIn("source could not be read for posting", validate_source_file(proposal(), "fictional.pdf")[0])

    def test_unsupported_numeric_layouts_block_instead_of_silently_passing(self):
        for row in (
            "PEN-1 Blue Pen 3 0,10 0,30", "PEN-1 Blue Pen 3 JOD0.10 0.30",
            "PEN-1 Blue Pen 3 0.10", "PEN-1 Blue Pen three 0.10 0.30",
            "PEN-1 Blue Pen 3 0.10 0.30 discount 0.00", "PEN-1 Blue Pen 3\n0.10 0.30",
        ):
            with self.subTest(row=row):
                source = reading(SOURCE_TEXT.replace("PEN-1 Blue Pen 3 0.10 0.30", row))
                self.assertIn("unsupported", "; ".join(validate_source_reading(proposal(), source)))

    def test_missing_proposed_row_and_extra_source_row_block(self):
        source = reading(SOURCE_TEXT.replace("Subtotal", "INK-2 Black Ink 2 1.00 2.00\nSubtotal"))
        self.assertIn("not covered by exactly one", "; ".join(validate_source_reading(proposal(), source)))
        draft = proposal()
        draft.items.append(draft.items[0].model_copy(deep=True, update={
            "line_number": 2, "product_name": field("Missing Ink"),
        }))
        self.assertIn("missing or ambiguous", "; ".join(validate_source_reading(draft, reading())))

    def test_a_source_row_cannot_corroborate_two_proposed_items(self):
        draft = proposal()
        draft.items.append(draft.items[0].model_copy(deep=True, update={"line_number": 2}))
        self.assertIn("repeats a source row", "; ".join(validate_source_reading(draft, reading())))

    def test_duplicate_source_rows_are_ambiguous_even_with_matching_totals(self):
        source = reading(SOURCE_TEXT.replace("Subtotal", "PEN-1 Blue Pen 3 0.10 0.30\nSubtotal"))
        self.assertIn("missing or ambiguous", "; ".join(validate_source_reading(proposal(), source)))

    def test_same_name_rows_with_different_codes_are_corroborated_one_to_one(self):
        draft = proposal()
        draft.items.append(draft.items[0].model_copy(deep=True, update={
            "line_number": 2, "supplier_sku": field("PEN-2"),
        }))
        draft.subtotal, draft.total = field("0.60"), field("0.62")
        text = SOURCE_TEXT.replace("Subtotal 0.30", "PEN-2 Blue Pen 3 0.10 0.30\nSubtotal 0.60").replace("Total 0.32", "Total 0.62")
        self.assertEqual(validate_source_reading(draft, reading(text)), [])

    def test_printed_line_amount_and_totals_are_independent_checks(self):
        for old, new, message in (
            ("3 0.10 0.30", "3 0.10 0.40", "printed line amount"),
            ("Subtotal 0.30", "Subtotal 0.40", "printed subtotal"),
            ("Tax 0.02", "Tax 0.20", "printed total"),
            ("Total 0.32", "Total 0.50", "printed total"),
            ("Total 0.32", "Total 0,32", "unsupported"),
        ):
            with self.subTest(new=new):
                draft = proposal()
                draft.subtotal = draft.tax = draft.total = None
                self.assertIn(message, "; ".join(validate_source_reading(draft, reading(SOURCE_TEXT.replace(old, new)))))

    def test_unknown_table_header_and_unknown_footer_block(self):
        for text in (
            SOURCE_TEXT.replace("PEN-1", "Description Cost Qty Amount\nPEN-1", 1),
            SOURCE_TEXT + "\nINK-2 Black Ink 2 1.00 2.00",
            SOURCE_TEXT.replace("Subtotal 0.30", "Subtotal 0.30\nDiscount 0.00"),
        ):
            with self.subTest(text=text):
                self.assertIn("unsupported", "; ".join(validate_source_reading(proposal(), reading(text))))

    def test_supported_header_and_page_local_evidence(self):
        text = SOURCE_TEXT.replace("PEN-1", "Code / Barcode Description Qty Unit cost Line total\nPEN-1", 1)
        self.assertEqual(validate_source_reading(proposal(), reading(text)), [])
        draft = proposal()
        draft.items[0].quantity.page = 2
        self.assertIn("source row page", "; ".join(validate_source_reading(draft, reading())))

    def test_second_ocr_must_confirm_dates_totals_and_complete_row_coverage(self):
        for alternate in (
            SOURCE_TEXT.replace("2026/11/04", "2026/11/05"),
            SOURCE_TEXT.replace("Total 0.32", "Total 0.52"),
            SOURCE_TEXT.replace("Subtotal", "INK-2 Black Ink 2 1.00 2.00\nSubtotal"),
            SOURCE_TEXT.replace("3 0.10 0.30", "3 0,10 0,30"),
        ):
            with self.subTest(alternate=alternate):
                self.assertIn("second OCR reading", "; ".join(validate_source_reading(proposal(), reading(), reading(alternate))))

    def test_supported_multipage_table_requires_coverage_on_every_page(self):
        source = reading(SOURCE_TEXT.split("Subtotal")[0])
        source.pages.append(PageReading(2, "PDF text extraction", (
            "Code / Barcode Description Qty Unit cost Line total\n"
            "INK-2 Black Ink 1 0.20 0.20\nSubtotal 0.50\nTax 0.02\nTotal 0.52"
        )))
        draft = proposal()
        self.assertIn("not covered by exactly one", "; ".join(validate_source_reading(draft, source)))
        second_item = draft.items[0].model_copy(deep=True, update={
            "line_number": 2, "product_name": field("Black Ink"), "supplier_sku": field("INK-2"),
            "quantity": field("1"), "unit_purchase_cost": field("0.20"),
        })
        for name in ("product_name", "supplier_sku", "quantity", "unit_purchase_cost"):
            getattr(second_item, name).page = 2
        draft.items.append(second_item)
        draft.subtotal, draft.total = field("0.50"), field("0.52")
        self.assertEqual(validate_source_reading(draft, source), [])
