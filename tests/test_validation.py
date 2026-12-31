"""Protect existing field, decimal, evidence, and source rules without OCR."""

from unittest.mock import patch

from pydantic import ValidationError

from invoice_app.document_reader import DocumentReadError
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

    def test_ambiguous_and_conflicting_printed_dates(self):
        for printed, expected in [
            ("05/11/2026", "ambiguous"), ("2026/11/05", "does not agree"),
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
            ) as reader:
                self.assertEqual(validate_source_file(proposal(), "fictional.pdf"), [])
                self.assertEqual(reader.call_count, expected_calls)
                if scanned:
                    reader.assert_called_with("fictional.pdf", ocr_dpi=350, ocr_psm=4)

    def test_unreadable_source_becomes_a_blocking_issue(self):
        with patch("invoice_app.source_validation.read_invoice", side_effect=DocumentReadError("unreadable")):
            self.assertIn("source could not be read for posting", validate_source_file(proposal(), "fictional.pdf")[0])
