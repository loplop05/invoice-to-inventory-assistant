"""Check an agent proposal against the invoice file before any inventory write."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import unicodedata
from typing import Literal

from invoice_app.document_reader import DocumentReadError, InvoiceReading, read_invoice, source_file_hash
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
ROW_NUMBERS = re.compile(
    r"(?<!\S)(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s*$"
)
TOTAL_LABEL = re.compile(r"^(subtotal|tax|vat|(?:grand\s+)?total)\b", re.IGNORECASE)
PRINTED_TOTAL = re.compile(
    r"^(subtotal|tax|vat|(?:grand\s+)?total(?:\s+due)?)(?:\s*\((?:\d+(?:\.\d+)?%|JOD)\))?"
    r"\s*:?\s*(?:JOD\s+)?(\d+(?:\.\d+)?)(?:\s+JOD)?\s*$", re.IGNORECASE
)


@dataclass(frozen=True)
class SourceRow:
    page: int
    line: int
    text: str


def _words(value: str | None) -> str:
    normalized = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(re.findall(r"[a-z0-9]+", normalized))


def _exact_code_in(value: str, text: str) -> bool:
    return re.search(
        rf"(?<![\w./-]){re.escape(value)}(?![\w./-])",
        text,
        flags=re.IGNORECASE,
    ) is not None


def _page_text(field: EvidenceField, reading: InvoiceReading) -> str | None:
    page = field.page
    if page is None or not 1 <= page <= len(reading.pages):
        return None
    return reading.pages[page - 1].text


def _row_numbers_match(
    row: str, quantity: str | None, cost: str | None,
) -> Literal["confirmed", "mismatch", "unsupported"]:
    """Support only quantity, unit cost, line amount in that order."""

    trailing_numbers = ROW_NUMBERS.search(row)
    if trailing_numbers is None:
        return "unsupported"
    try:
        printed_quantity, printed_cost, printed_amount = map(Decimal, trailing_numbers.groups())
        proposed_quantity, proposed_cost = Decimal(quantity or ""), Decimal(cost or "")
        if not proposed_quantity.is_finite() or not proposed_cost.is_finite():
            return "unsupported"
        if (printed_quantity != proposed_quantity or printed_cost != proposed_cost
                or abs(printed_quantity * printed_cost - printed_amount) > Decimal("0.01")):
            return "mismatch"
        return "confirmed"
    except (InvalidOperation, ValueError):
        return "unsupported"


def _row_description(row: str, supplier_sku: str, barcode: str) -> str | None:
    """Isolate a conventional line description between its code and amounts."""

    trailing_numbers = ROW_NUMBERS.search(row)
    if trailing_numbers is None:
        return None
    description = row[:trailing_numbers.start()].strip()
    for code in (supplier_sku, barcode):
        if code and re.match(rf"^{re.escape(code)}\s+", description, re.IGNORECASE):
            description = re.sub(rf"^{re.escape(code)}\s+", "", description, count=1, flags=re.IGNORECASE)
    return re.sub(r"^[-–—]\s+", "", description, count=1)


def _table_header(text: str) -> bool:
    return re.fullmatch(
        r"(?:(?:item code|code barcode|supplier sku|supplier code|sku|code|barcode) )?"
        r"(?:description|product description|product name|item description) "
        r"(?:qty|quantity) (?:unit cost|unit price|unit purchase cost) (?:line total|amount|total)",
        _words(text),
    ) is not None


def _source_table(reading: InvoiceReading) -> tuple[list[SourceRow], dict[str, Decimal], list[str]]:
    """Read a bounded, conventional table independently of proposed line count.

    The existing layout starts immediately after Invoice date, optionally with
    a recognized header. Every nonempty table line must be accounted
    for; wrapped descriptions, reordered columns and unfamiliar footers block.
    """

    lines = [SourceRow(page.page_number, number, text.strip())
             for page in reading.pages for number, text in enumerate(page.text.splitlines(), 1)
             if text.strip()]
    start = next((index + 1 for index, row in enumerate(lines)
                  if "invoice date:" in row.text.casefold()), None)
    if start is None:
        start = next((index + 1 for index, row in enumerate(lines) if _table_header(row.text)), None)
    if start is None:
        return [], {}, ["source row layout is unsupported: no table boundary was found."]
    rows: list[SourceRow] = []
    totals: dict[str, Decimal] = {}
    issues: list[str] = []
    ended = False
    header_seen = False
    for row in lines[start:]:
        if _table_header(row.text) and not ended:
            header_seen = True
            continue
        if re.fullmatch(r"Page\s+\d+(?:\s+of\s+\d+)?", row.text, re.IGNORECASE):
            continue
        if TOTAL_LABEL.match(row.text):
            ended = True
            match = PRINTED_TOTAL.fullmatch(row.text)
            if match is None:
                issues.append(f"printed total layout is unsupported on page {row.page}: {row.text}")
                continue
            label = match[1].casefold()
            label = "tax" if label == "vat" else "total" if label in {"total", "total due", "grand total", "grand total due"} else label
            if label in totals:
                issues.append(f"printed {label} is repeated; source totals are unsupported.")
            totals[label] = Decimal(match[2])
            continue
        if not rows and not ended and re.fullmatch(r"Currency:\s*JOD", row.text, re.IGNORECASE):
            continue
        if not rows and not ended and not header_seen and re.fullmatch(
            r"Bill To:\s+\S.*?\s+Currency:\s*JOD", row.text, re.IGNORECASE,
        ):
            continue
        if ended:
            if re.fullmatch(r"Thank you[.!]?", row.text, re.IGNORECASE):
                continue
            if re.fullmatch(r"Payment terms:\s*\d+ days from invoice date\.", row.text, re.IGNORECASE):
                continue
            if row.text.casefold() == "sample - fictional data - not for payment":
                continue
            issues.append(f"source footer/row layout is unsupported on page {row.page}: {row.text}")
            continue
        rows.append(row)
        if ROW_NUMBERS.search(row.text) is None:
            issues.append(f"source row on page {row.page}, text line {row.line} has an unsupported numeric layout.")
    if not rows:
        issues.append("source has no corroboratable item rows.")
    return rows, totals, issues


def _validate_printed_totals(
    proposal: InvoiceProposal, rows: list[SourceRow], totals: dict[str, Decimal],
) -> list[str]:
    issues: list[str] = []
    for label, printed in totals.items():
        extracted = getattr(proposal, label)
        if extracted is not None and extracted.value:
            try:
                value = Decimal(extracted.value)
                if not value.is_finite() or abs(value - printed) > Decimal("0.01"):
                    issues.append(f"extracted {label} disagrees with the printed {label}.")
            except InvalidOperation:
                issues.append(f"extracted {label} is unsupported.")
    numbers = [ROW_NUMBERS.search(row.text) for row in rows]
    if not rows or any(match is None for match in numbers):
        return issues  # Unsupported rows already block; do not guess their amounts.
    line_sum = sum((Decimal(match[3]) for match in numbers), Decimal("0"))
    if "subtotal" in totals and abs(line_sum - totals["subtotal"]) > Decimal("0.01"):
        issues.append("source row amounts do not match the printed subtotal.")
    if "total" in totals and abs(line_sum + totals.get("tax", Decimal("0")) - totals["total"]) > Decimal("0.01"):
        issues.append("source row amounts plus printed tax do not match the printed total.")
    return issues


def _printed_date(text: str) -> tuple[date | None, str | None]:
    header_line = next(
        (line for line in text.splitlines() if "invoice date:" in line.casefold()),
        None,
    )
    if header_line is None:
        return None, "invoice date label was not found in source text."
    date_part = re.split(r"invoice date:\s*", header_line, maxsplit=1, flags=re.IGNORECASE)[-1]
    matches = list(DATE_PATTERN.finditer(date_part))
    if not matches:
        return None, "invoice date could not be read from source text."
    if len(matches) != 1:
        return None, "invoice date has more than one printed value."
    raw = matches[0].group(0)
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

    issues = _validate_reading(proposal, reading)
    if second_reading is not None:
        issues.extend(f"second OCR reading: {issue}" for issue in _validate_reading(proposal, second_reading))
    return issues


def _validate_reading(proposal: InvoiceProposal, reading: InvoiceReading) -> list[str]:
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
        if source is None:
            issues.append(f"{label} has no source page in the file.")
        elif (_exact_code_in(value, source) if label == "invoice number" else _words(value) in _words(source)) is False:
            issues.append(f"{label} is not confirmed by source text.")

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

    rows, totals, table_issues = _source_table(reading)
    issues.extend(table_issues)
    used_rows: set[SourceRow] = set()
    for item in proposal.items:
        name = (item.product_name.value or "").strip()
        supplier_sku = (item.supplier_sku.value or "").strip()
        barcode = (item.barcode.value or "").strip()
        candidates = [row for row in rows if row.page == item.product_name.page and name
                      and f" {_words(name)} " in f" {_words(row.text)} "]
        if len(candidates) > 1:
            candidates = [row for row in candidates
                          if _row_numbers_match(row.text, item.quantity.value, item.unit_purchase_cost.value) == "confirmed"
                          and _words(_row_description(row.text, supplier_sku, barcode)) == _words(name)
                          and all(not code or _exact_code_in(code, row.text) for code in (supplier_sku, barcode))]
        source_row = candidates[0] if len(candidates) == 1 else None
        row = source_row.text if source_row else None
        if source_row is None:
            issues.append(f"line {item.line_number} product name is not confirmed by one unique source row (missing or ambiguous).")
        else:
            if source_row in used_rows:
                issues.append(f"line {item.line_number} repeats a source row already used by another line.")
            used_rows.add(source_row)
            status = _row_numbers_match(row, item.quantity.value, item.unit_purchase_cost.value)
            if status == "unsupported":
                issues.append(f"line {item.line_number} source row has an unsupported numeric layout.")
            elif status == "mismatch":
                issues.append(f"line {item.line_number} quantity or cost disagrees with source row or printed line amount.")
            for field in (item.quantity, item.unit_purchase_cost, item.supplier_sku, item.barcode):
                if field.value and field.page != source_row.page:
                    issues.append(f"line {item.line_number} field evidence is not on its source row page.")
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
        if supplier_sku and supplier_sku == barcode:
            issues.append(f"line {item.line_number} repeats one code as both SKU and barcode.")
        if re.search(r"(?i)(?:o\d|\do)", supplier_sku):
            issues.append(f"line {item.line_number} supplier SKU has an O/0 ambiguity.")
        if re.fullmatch(r"\d{13}", supplier_sku) and not barcode:
            issues.append(
                f"line {item.line_number} has a 13-digit code classified only as supplier SKU."
            )

    for row in rows:
        if row not in used_rows:
            issues.append(f"source row on page {row.page}, text line {row.line} is not covered by exactly one proposed item.")
    issues.extend(_validate_printed_totals(proposal, rows, totals))
    return issues


def validate_source_file(proposal: InvoiceProposal, file_path: str | Path) -> list[str]:
    """Read the original invoice and check two OCR passes for scanned pages."""

    try:
        path = Path(file_path)
        before_hash = source_file_hash(path)
        reading = read_invoice(file_path)
        second_reading = (
            read_invoice(file_path, ocr_dpi=SECOND_OCR_DPI, ocr_psm=SECOND_OCR_PSM,
                         _primary_reading=reading)
            if "Tesseract OCR" in reading.methods_used
            else None
        )
        if source_file_hash(path) != before_hash:
            return ["source changed while it was being checked; reload the invoice."]
    except (DocumentReadError, OSError) as error:
        return [f"source could not be read for posting: {error}"]
    return validate_source_reading(proposal, reading, second_reading)
