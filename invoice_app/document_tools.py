"""A one-page OCR retry tool bound to the current saved invoice."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from invoice_app.document_reader import InvoiceReading, read_invoice_page
from invoice_app.invoice_agent import AgentTool


RETRY_DPI = 450
RETRY_PSM = 6


def create_ocr_retry_tool(
    file_path: str | Path,
    reading: InvoiceReading,
) -> AgentTool:
    """Allow one alternate OCR pass per scanned page, with no model-chosen path."""

    saved_file = Path(file_path)
    retries: dict[int, dict[str, Any]] = {}
    failures: dict[int, Exception] = {}

    def retry(arguments: dict[str, Any]) -> dict[str, Any]:
        if set(arguments) != {"page_number"} or type(arguments["page_number"]) is not int:
            raise ValueError("OCR retry requires only an integer page_number.")
        page_number = arguments["page_number"]
        if page_number < 1 or page_number > len(reading.pages):
            raise ValueError("The requested page is outside this invoice.")
        if reading.pages[page_number - 1].method != "Tesseract OCR":
            raise ValueError("An OCR retry is available only for scanned pages.")
        if page_number in failures:
            raise failures[page_number]
        if page_number not in retries:
            try:
                page = read_invoice_page(
                    saved_file,
                    page_number,
                    ocr_dpi=RETRY_DPI,
                    ocr_psm=RETRY_PSM,
                )
            except Exception as error:
                failures[page_number] = error
                raise
            retries[page_number] = {
                "page_number": page_number,
                "dpi": RETRY_DPI,
                "text": page.text,
            }
        return retries[page_number]

    return AgentTool(
        name="read_invoice_text",
        description=(
            "Read one scanned page a second time at higher local OCR resolution "
            "when a required character or product description is unclear. "
            "Only one extra OCR reading is available per page."
        ),
        parameters={
            "type": "object",
            "properties": {"page_number": {"type": "integer"}},
            "required": ["page_number"],
            "additionalProperties": False,
        },
        handler=retry,
    )
