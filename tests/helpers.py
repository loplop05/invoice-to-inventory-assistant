"""Small fictional fixtures and guards against accidental external work."""

import unittest
import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

from invoice_app.document_reader import InvoiceReading, PageReading
from invoice_app.invoice_models import EvidenceField, InvoiceLineProposal, InvoiceProposal


class OfflineTestCase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Windows creates a private socket pair when the event loop starts.
        # Construct it before network guards, then keep all model/tool work guarded.
        runner = asyncio.Runner()
        runner.get_loop()
        self.addCleanup(runner.close)
        self.enterContext(patch("invoice_app.invoice_agent.asyncio.run", runner.run))
        for target in (
            "pyodbc.connect",
            "socket.socket.connect",
            "socket.socket.connect_ex",
            "invoice_app.document_reader.subprocess.run",
            "invoice_app.document_reader.pymupdf.open",
            "invoice_app.invoice_agent.AsyncOpenAI",
        ):
            self.enterContext(patch(target, side_effect=AssertionError(
                f"Offline test attempted external work: {target}"
            )))
        # A developer's ignored .env must not affect tests or expose credentials.
        self.enterContext(patch("invoice_app.invoice_agent.load_dotenv"))
        self.enterContext(patch("invoice_app.access.load_dotenv"))
        self.enterContext(patch("invoice_app.database.load_dotenv"))
        self.enterContext(patch("invoice_app.storage.base.load_dotenv"))
        self.enterContext(patch("invoice_app.rag_client.load_dotenv"))
        self.enterContext(patch.dict(os.environ, {"APP_DEPLOYMENT": "local", "APP_LOCAL_PERMISSIONS": "read,review,post", "APP_ENV": "development",
                                                 "INVENTORY_SOURCE": "sqlserver", "SQL_SERVER": "offline.invalid",
                                                 "SQL_DATABASE": "OfflineInventory", "SQL_AUTH": "windows"}))
        # Avoid importing Streamlit's runtime under the subprocess/network guards.
        self.enterContext(patch.dict(sys.modules, {"streamlit": SimpleNamespace(
            get_option=Mock(return_value="127.0.0.1"),
        )}))


def field(value, *, confidence=1.0):
    return EvidenceField(
        value=value, confidence=confidence if value is not None else None,
        evidence=value or "", page=1 if value is not None else None,
    )


def proposal():
    return InvoiceProposal(
        supplier_name=field("Example Supplies"), invoice_number=field("INV-42"),
        invoice_date=field("2026-11-04"), subtotal=field("0.30"),
        tax=field("0.02"), total=field("0.32"), issues=[],
        items=[InvoiceLineProposal(
            line_number=1, product_name=field("Blue Pen"),
            supplier_sku=field("PEN-1"), barcode=field(None),
            quantity=field("3"), unit_purchase_cost=field("0.10"),
            match_type=None, matched_product_id=None,
        )],
    )


SOURCE_TEXT = (
    "Example Supplies\nInvoice number: INV-42\nInvoice date: 2026/11/04\n"
    "PEN-1 Blue Pen 3 0.10 0.30\nSubtotal 0.30\nTax 0.02\nTotal 0.32"
)


def reading(text=SOURCE_TEXT, *, scanned=False):
    return InvoiceReading(pages=[PageReading(
        page_number=1, method="Tesseract OCR" if scanned else "PDF text extraction",
        text=text,
    )])
