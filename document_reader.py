"""Read text from digital and scanned invoice files."""

from dataclasses import dataclass
from pathlib import Path
import subprocess

import pymupdf


SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
MINIMUM_NATIVE_TEXT_LENGTH = 40
OCR_DPI = 300
OCR_PSM = 4


class DocumentReadError(Exception):
    """A user-friendly error raised when an invoice cannot be read."""


@dataclass(frozen=True)
class PageReading:
    page_number: int
    method: str
    text: str


@dataclass(frozen=True)
class InvoiceReading:
    pages: list[PageReading]

    @property
    def text(self) -> str:
        sections = []
        for page in self.pages:
            page_text = page.text if page.text else "[No text recognized]"
            sections.append(
                f"--- Page {page.page_number} - {page.method} ---\n{page_text}"
            )
        return "\n\n".join(sections)

    @property
    def unreadable_pages(self) -> list[int]:
        return [page.page_number for page in self.pages if not page.text.strip()]

    @property
    def methods_used(self) -> list[str]:
        return list(dict.fromkeys(page.method for page in self.pages))


def _read_page(
    page: pymupdf.Page,
    page_number: int,
    ocr_dpi: int,
    ocr_psm: int,
) -> PageReading:
    """Use the PDF text layer first, then Tesseract when needed."""
    native_text = page.get_text("text", sort=True).strip()

    if len(native_text) >= MINIMUM_NATIVE_TEXT_LENGTH:
        return PageReading(
            page_number=page_number,
            method="PDF text extraction",
            text=native_text,
        )

    try:
        image_bytes = page.get_pixmap(dpi=ocr_dpi).tobytes("png")
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", str(ocr_psm)],
            input=image_bytes,
            capture_output=True,
            check=True,
            timeout=30,
        )
        recognized_text = result.stdout.decode("utf-8", errors="replace").strip()
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise DocumentReadError(
            "Tesseract could not read this page. Check that Tesseract and its "
            "English language data are installed."
        ) from error

    return PageReading(
        page_number=page_number,
        method="Tesseract OCR",
        text=recognized_text,
    )


def read_invoice(
    file_path: str | Path,
    *,
    ocr_dpi: int = OCR_DPI,
    ocr_psm: int = OCR_PSM,
) -> InvoiceReading:
    """Read an English PDF or image and return text page by page."""
    path = Path(file_path)

    if ocr_dpi < 1:
        raise DocumentReadError("OCR resolution must be a positive DPI value.")
    if ocr_psm not in {4, 6}:
        raise DocumentReadError("OCR page mode must be 4 or 6.")

    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise DocumentReadError("Choose a PDF, PNG, JPG, or JPEG invoice.")

    if not path.is_file():
        raise DocumentReadError("The saved invoice file could not be found.")

    try:
        document = pymupdf.open(
            stream=path.read_bytes(),
            filetype=path.suffix.lower().lstrip("."),
        )
    except Exception as error:
        raise DocumentReadError("This file could not be opened as a document.") from error

    pages = []
    try:
        for index, page in enumerate(document, start=1):
            pages.append(_read_page(page, index, ocr_dpi, ocr_psm))
    finally:
        document.close()

    if not pages:
        raise DocumentReadError("This document does not contain any pages.")

    return InvoiceReading(pages=pages)


def read_invoice_page(
    file_path: str | Path,
    page_number: int,
    *,
    ocr_dpi: int,
    ocr_psm: int,
) -> PageReading:
    """Retry one known scanned page without rereading every page in the invoice."""

    path = Path(file_path)
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS or not path.is_file():
        raise DocumentReadError("The saved invoice file cannot be read for OCR retry.")
    if ocr_dpi < 1 or ocr_psm not in {4, 6}:
        raise DocumentReadError("The OCR retry settings are invalid.")
    try:
        document = pymupdf.open(
            stream=path.read_bytes(),
            filetype=path.suffix.lower().lstrip("."),
        )
    except Exception as error:
        raise DocumentReadError("This file could not be opened for OCR retry.") from error
    try:
        if page_number < 1 or page_number > len(document):
            raise DocumentReadError("The requested OCR page is outside this invoice.")
        return _read_page(document[page_number - 1], page_number, ocr_dpi, ocr_psm)
    finally:
        document.close()
