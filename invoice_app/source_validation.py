"""Check an agent proposal against the invoice file before any inventory write."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import unicodedata

from invoice_app.document_reader import DocumentReadError, InvoiceReading, read_invoice
from invoice_app.invoice_models import EvidenceField, InvoiceProposal


SECOND_OCR_PSM = 4
SECOND_OCR_DPI = 350
MISSING_CODES = {"-", "–", "—", "n/a", "na", "null", "none"}
MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
DATE_PATTERN = re.compile(
    r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|"
    r"\d{1,2}[-/]\d{1,2}[-/]\d{4}|"
    r"\d{1,2}[- ]+[A-Za-z]{3,9}[- ]+\d{4})\b"
)


def _words(value: str | None) -> str:
    normalized = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(re.findall(r"[a-z0-9]+", normalized))


def _exact_code_in(value: str, text: str) -> bool:
    return re.search(
        rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])",
        text,
        flags=re.IGNORECASE,
    ) is not None


def _page_text(field: EvidenceField, reading: InvoiceReading) -> str | None:
    page = field.page
    if page is None or not 1 <= page <= len(reading.pages):
        return None
    return reading.pages[page - 1].text


def _match_row(text: str, product_name: str) -> str | None:
    target = _words(product_name)
    if not target:
        return None
    for line in text.splitlines():
        if target in _words(line):
            return line
    return None


def _row_numbers_match(row: str, quantity: str | None, cost: str | None) -> bool:
    trailing_numbers = re.search(
        r"(?<!\S)(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+\d+(?:\.\d+)?\s*$",
        row,
    )
    if trailing_numbers is None:
        return True  # Other invoice layouts may not end with three numeric columns.
    try:
        return Decimal(trailing_numbers[1]) == Decimal(quantity or "") and Decimal(
            trailing_numbers[2]
        ) == Decimal(cost or "")
    except InvalidOperation:
        return True  # The field validator handles malformed decimal values.


def _row_description(row: str, supplier_sku: str, barcode: str) -> str | None:
    """Isolate a conventional line description between its code and amounts."""

    trailing_numbers = re.search(
        r"(?<!\S)\d+(?:\.\d+)?\s+\d+(?:\.\d+)?\s+\d+(?:\.\d+)?\s*$",
        row,
    )
    if trailing_numbers is None:
        return None
    description = row[:trailing_numbers.start()].strip()
    for code in (supplier_sku, barcode):
        if code and re.match(rf"^{re.escape(code)}\s+", description, re.IGNORECASE):
            return re.sub(rf"^{re.escape(code)}\s+", "", description, count=1, flags=re.IGNORECASE)
    return re.sub(r"^[-–—]\s+", "", description, count=1)


def _printed_date(text: str) -> tuple[date | None, str | None]:
    header_line = next(
        (line for line in text.splitlines() if "invoice date:" in line.casefold()),
        None,
    )
    if header_line is None:
        return None, "invoice date label was not found in source text."
    date_part = re.split(r"invoice date:\s*", header_line, maxsplit=1, flags=re.IGNORECASE)[-1]
    match = DATE_PATTERN.search(date_part)
    if match is None:
        return None, "invoice date could not be read from source text."
    raw = match.group(0)
    try:
        if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", raw):
            year, month, day = (int(part) for part in re.split(r"[-/]", raw))
            return date(year, month, day), None
        if re.fullmatch(r"\d{1,2}[-/]\d{1,2}[-/]\d{4}", raw):
            first, second, year = (int(part) for part in re.split(r"[-/]", raw))
            if first <= 12 and second <= 12 and first != second:
                return None, f"numeric invoice date {raw} is ambiguous."
            day, month = (first, second) if first > 12 or first == second else (second, first)
            return date(year, month, day), None
        day_text, month_text, year_text = re.split(r"[- ]+", raw)
        month = MONTHS.get(month_text[:3].casefold())
        if month is None:
            return None, f"invoice date month in {raw} is not recognized."
        return date(int(year_text), month, int(day_text)), None
    except ValueError:
        return None, f"invoice date {raw} is invalid."


def validate_source_reading(
    proposal: InvoiceProposal,
    reading: InvoiceReading,
    second_reading: InvoiceReading | None = None,
) -> list[str]:
    """Return issues for values that the source text cannot independently support."""

    issues: list[str] = []
    if reading.unreadable_pages:
        issues.append(f"source pages {reading.unreadable_pages} have no readable text.")

    for label, field in (
        ("supplier name", proposal.supplier_name),
        ("invoice number", proposal.invoice_number),
    ):
        value = (field.value or "").strip()
        if not value:
            continue
        source = _page_text(field, reading)
        alternate = _page_text(field, second_reading) if second_reading else None
        if source is None:
            issues.append(f"{label} has no source page in the file.")
        elif (_exact_code_in(value, source) if label == "invoice number" else _words(value) in _words(source)) is False:
            issues.append(f"{label} is not confirmed by source text.")
        if alternate is not None and (
            _exact_code_in(value, alternate)
            if label == "invoice number"
            else _words(value) in _words(alternate)
        ) is False:
            issues.append(f"{label} disagrees with the second OCR reading.")

    invoice_number = (proposal.invoice_number.value or "").strip()
    if any(character.isspace() for character in invoice_number):
        issues.append("invoice number contains an uncertain internal space.")

    date_source = _page_text(proposal.invoice_date, reading)
    if date_source is None:
        issues.append("invoice date has no source page in the file.")
    else:
        printed, date_issue = _printed_date(date_source)
        if date_issue:
            issues.append(date_issue)
        elif printed and proposal.invoice_date.value != printed.isoformat():
            issues.append("invoice date does not agree with the printed date.")

    for item in proposal.items:
        name = (item.product_name.value or "").strip()
        if not name:
            continue
        page_text = _page_text(item.product_name, reading)
        alternate_text = _page_text(item.product_name, second_reading) if second_reading else None
        row = _match_row(page_text, name) if page_text is not None else None
        second_row = _match_row(alternate_text, name) if alternate_text is not None else None
        if row is None:
            issues.append(f"line {item.line_number} product name is not confirmed by source text.")
        elif not _row_numbers_match(row, item.quantity.value, item.unit_purchase_cost.value):
            issues.append(f"line {item.line_number} quantity or cost disagrees with source row.")
        if alternate_text is not None and second_row is None:
            issues.append(f"line {item.line_number} product name disagrees with the second OCR reading.")
        elif second_row is not None and not _row_numbers_match(
            second_row, item.quantity.value, item.unit_purchase_cost.value
        ):
            issues.append(f"line {item.line_number} quantity or cost disagrees with second OCR reading.")

        supplier_sku = (item.supplier_sku.value or "").strip()
        barcode = (item.barcode.value or "").strip()
        if row is not None:
            description = _row_description(row, supplier_sku, barcode)
            if description is not None and _words(name) != _words(description):
                issues.append(f"line {item.line_number} product name omits or changes source row text.")
        for label, value in (("supplier SKU", supplier_sku), ("barcode", barcode)):
            if not value:
                continue
            if value.casefold() in MISSING_CODES:
                issues.append(f"line {item.line_number} {label} is a blank-code placeholder.")
                continue
            if row is not None and not _exact_code_in(value, row):
                issues.append(f"line {item.line_number} {label} is not on the product row.")
            if second_row is not None and not _exact_code_in(value, second_row):
                issues.append(f"line {item.line_number} {label} disagrees with second OCR reading.")
        if supplier_sku and supplier_sku == barcode:
            issues.append(f"line {item.line_number} repeats one code as both SKU and barcode.")
        if re.search(r"(?i)(?:o\d|\do)", supplier_sku):
            issues.append(f"line {item.line_number} supplier SKU has an O/0 ambiguity.")
        if re.fullmatch(r"\d{13}", supplier_sku) and not barcode:
            issues.append(
                f"line {item.line_number} has a 13-digit code classified only as supplier SKU."
            )

    return issues


def validate_source_file(proposal: InvoiceProposal, file_path: str | Path) -> list[str]:
    """Read the original invoice and check two OCR passes for scanned pages."""

    try:
        reading = read_invoice(file_path)
        second_reading = (
            read_invoice(file_path, ocr_dpi=SECOND_OCR_DPI, ocr_psm=SECOND_OCR_PSM)
            if "Tesseract OCR" in reading.methods_used
            else None
        )
    except DocumentReadError as error:
        return [f"source could not be read for posting: {error}"]
    return validate_source_reading(proposal, reading, second_reading)
