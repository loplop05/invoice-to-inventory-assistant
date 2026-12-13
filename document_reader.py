"""Read text from digital and scanned invoice files."""

from dataclasses import dataclass
from pathlib import Path

import pymupdf


SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
MINIMUM_NATIVE_TEXT_LENGTH = 40
OCR_DPI = 220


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


def _read_page(page: pymupdf.Page, page_number: int) -> PageReading:
    """Use the PDF text layer first, then Tesseract when needed."""
    native_text = page.get_text("text", sort=True).strip()

    if len(native_text) >= MINIMUM_NATIVE_TEXT_LENGTH:
        return PageReading(
            page_number=page_number,
            method="PDF text extraction",
            text=native_text,
        )

    try:
        ocr_text_page = page.get_textpage_ocr(
            language="eng",
            dpi=OCR_DPI,
            full=True,
        )
        recognized_text = page.get_text(
            "text",
            textpage=ocr_text_page,
            sort=True,
        ).strip()
    except RuntimeError as error:
        raise DocumentReadError(
            "Tesseract could not read this page. Check that Tesseract and its "
            "English language data are installed."
        ) from error

    return PageReading(
        page_number=page_number,
        method="Tesseract OCR",
        text=recognized_text,
    )


def read_invoice(file_path: str | Path) -> InvoiceReading:
    """Read an English PDF or image and return text page by page."""
    path = Path(file_path)

    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise DocumentReadError("Choose a PDF, PNG, JPG, or JPEG invoice.")

    if not path.is_file():
        raise DocumentReadError("The saved invoice file could not be found.")

    try:
        document = pymupdf.open(path)
    except Exception as error:
        raise DocumentReadError("This file could not be opened as a document.") from error

    pages = []
    try:
        for index, page in enumerate(document, start=1):
            pages.append(_read_page(page, index))
    finally:
        document.close()

    if not pages:
        raise DocumentReadError("This document does not contain any pages.")

    return InvoiceReading(pages=pages)
