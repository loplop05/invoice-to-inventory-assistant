"""Read text from digital and scanned invoice files."""

from dataclasses import dataclass
from pathlib import Path
from hashlib import sha256
import math
import subprocess
import tempfile
import time

import pymupdf
from PIL import Image

from invoice_app.resource_limits import (
    MAX_FILE_BYTES, MAX_PAGES, MAX_PAGE_PIXELS, MAX_DOCUMENT_PIXELS,
    MAX_DPI, MAX_PAGE_TEXT, MAX_INVOICE_TEXT,
    MAX_DOCUMENT_SECONDS, OCR_TIMEOUT_SECONDS,
)


SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
MINIMUM_NATIVE_TEXT_LENGTH = 40
OCR_DPI = 300
OCR_PSM = 4


class DocumentReadError(Exception):
    """A user-friendly error raised when an invoice cannot be read."""


def source_file_hash(file_path: str | Path) -> str:
    """Hash bounded source bytes without loading a second full copy into memory."""
    digest, size = sha256(), 0
    with Path(file_path).open("rb") as source:
        for block in iter(lambda: source.read(64 * 1024), b""):
            size += len(block)
            if size > MAX_FILE_BYTES:
                raise DocumentReadError("Invoice file exceeds the 25 MB limit.")
            digest.update(block)
    return digest.hexdigest()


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
    *,
    timeout_seconds: float = OCR_TIMEOUT_SECONDS,
) -> PageReading:
    """Use the PDF text layer first, then Tesseract when needed."""
    native_text = page.get_text("text", sort=True).strip()
    _check_text(native_text)

    if len(native_text) >= MINIMUM_NATIVE_TEXT_LENGTH:
        return PageReading(
            page_number=page_number,
            method="PDF text extraction",
            text=native_text,
        )

    try:
        image_bytes = page.get_pixmap(dpi=ocr_dpi).tobytes("png")
        with tempfile.TemporaryFile() as output:
            subprocess.run(
                ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", str(ocr_psm)],
                input=image_bytes, stdout=output, stderr=subprocess.DEVNULL,
                check=True, timeout=timeout_seconds,
            )
            if output.tell() > MAX_PAGE_TEXT * 4:
                raise DocumentReadError("OCR text exceeds the page limit.")
            output.seek(0)
            recognized_text = output.read(MAX_PAGE_TEXT * 4 + 1).decode("utf-8", errors="replace").strip()
            _check_text(recognized_text)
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


def _check_text(text):
    if len(text) > MAX_PAGE_TEXT:
        raise DocumentReadError("Invoice text exceeds the per-page limit; split the document before uploading.")


def _check_file(path):
    if path.stat().st_size > MAX_FILE_BYTES:
        raise DocumentReadError("Invoice file exceeds the 25 MB limit.")
    if path.suffix.lower() != ".pdf":
        try:
            with Image.open(path) as image:
                if image.width * image.height > MAX_PAGE_PIXELS:
                    raise DocumentReadError("Invoice photo exceeds the pixel limit.")
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
            raise DocumentReadError("Invoice photo exceeds the pixel limit.") from error
        except (OSError, ValueError) as error:
            raise DocumentReadError("The invoice photo cannot be opened.") from error


def _check_document(document, dpi):
    if not 1 <= len(document) <= MAX_PAGES:
        raise DocumentReadError("Invoice must contain between 1 and 20 pages.")
    pixels = 0
    decoded_pixels = 0
    image_count = 0
    seen_images = set()
    for page in document:
        width, height = page.rect.width, page.rect.height
        if not all(math.isfinite(value) and value > 0 for value in (width, height)):
            raise DocumentReadError("Invoice page dimensions are invalid.")
        page_pixels = math.ceil(width * dpi / 72) * math.ceil(height * dpi / 72)
        if page_pixels > MAX_PAGE_PIXELS:
            raise DocumentReadError("Invoice page exceeds the render pixel limit.")
        pixels += page_pixels
        for image in page.get_images(full=True):
            # Check embedded resolution as well as the eventual rendered page.
            image_count += 1
            if image_count > 200 or image[2] * image[3] > MAX_PAGE_PIXELS:
                raise DocumentReadError("Embedded invoice images exceed the pixel or count limit.")
            if image[0] not in seen_images:
                seen_images.add(image[0])
                decoded_pixels += image[2] * image[3]
                if decoded_pixels > MAX_DOCUMENT_PIXELS:
                    raise DocumentReadError("Embedded invoice images exceed the total pixel limit.")
    if pixels > MAX_DOCUMENT_PIXELS:
        raise DocumentReadError("Invoice exceeds the total render pixel limit.")


def read_invoice(
    file_path: str | Path,
    *,
    ocr_dpi: int = OCR_DPI,
    ocr_psm: int = OCR_PSM,
    _primary_reading: InvoiceReading | None = None,
) -> InvoiceReading:
    """Read an English PDF or image and return text page by page."""
    path = Path(file_path)

    if type(ocr_dpi) is not int or not 1 <= ocr_dpi <= MAX_DPI:
        raise DocumentReadError("OCR resolution must be an integer from 1 to 450 DPI.")
    if ocr_psm not in {4, 6}:
        raise DocumentReadError("OCR page mode must be 4 or 6.")

    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise DocumentReadError("Choose a PDF, PNG, JPG, or JPEG invoice.")

    if not path.is_file():
        raise DocumentReadError("The saved invoice file could not be found.")
    _check_file(path)

    try:
        document = pymupdf.open(
            stream=path.read_bytes(),
            filetype=path.suffix.lower().lstrip("."),
        )
    except Exception as error:
        raise DocumentReadError("This file could not be opened as a document.") from error

    pages = []
    deadline = time.monotonic() + MAX_DOCUMENT_SECONDS
    try:
        _check_document(document, ocr_dpi)
        if _primary_reading is not None and (
            len(_primary_reading.pages) != len(document)
            or [p.page_number for p in _primary_reading.pages] != list(range(1, len(document) + 1))
        ):
            raise DocumentReadError("Source pages changed during corroboration.")
        for index, page in enumerate(document, start=1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DocumentReadError("Invoice reading exceeded the document time limit.")
            primary = _primary_reading.pages[index - 1] if _primary_reading else None
            # Only used within a fresh source check on unchanged bytes. Never reuse
            # OCR text for its own independent second observation.
            if primary is not None and primary.method == "PDF text extraction":
                _check_text(primary.text)
                pages.append(primary)
            else:
                pages.append(_read_page(page, index, ocr_dpi, ocr_psm,
                                        timeout_seconds=min(OCR_TIMEOUT_SECONDS, remaining)))
            if len(InvoiceReading(pages).text) > MAX_INVOICE_TEXT:
                raise DocumentReadError("Invoice exceeds the total text limit.")
        if time.monotonic() > deadline:
            raise DocumentReadError("Invoice reading exceeded the document time limit.")
    except DocumentReadError:
        raise
    except Exception:
        raise DocumentReadError("Invoice content could not be read safely.") from None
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
    if type(ocr_dpi) is not int or not 1 <= ocr_dpi <= MAX_DPI or ocr_psm not in {4, 6}:
        raise DocumentReadError("The OCR retry settings are invalid.")
    _check_file(path)
    try:
        document = pymupdf.open(
            stream=path.read_bytes(),
            filetype=path.suffix.lower().lstrip("."),
        )
    except Exception as error:
        raise DocumentReadError("This file could not be opened for OCR retry.") from error
    try:
        _check_document(document, ocr_dpi)
        if type(page_number) is not int or page_number < 1 or page_number > len(document):
            raise DocumentReadError("The requested OCR page is outside this invoice.")
        return _read_page(document[page_number - 1], page_number, ocr_dpi, ocr_psm)
    except DocumentReadError:
        raise
    except Exception:
        raise DocumentReadError("The invoice page could not be read safely.") from None
    finally:
        document.close()
