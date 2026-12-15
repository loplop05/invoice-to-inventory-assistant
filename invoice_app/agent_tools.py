"""Narrow, read-only inventory tools available to the invoice agent."""

from __future__ import annotations

from typing import Any

from invoice_app.database import DatabaseSettings
from invoice_app.invoice_agent import AgentTool
from invoice_app.inventory_lookup import (
    check_duplicate,
    find_product_by_barcode,
    find_product_by_exact_name,
    find_supplier,
    find_supplier_product_code,
)


def create_inventory_lookup_tools(
    settings: DatabaseSettings | None = None,
) -> tuple[AgentTool, ...]:
    """Build read-only tools without exposing SQL or credentials to the model."""

    return (
        AgentTool(
            name="find_supplier",
            description=(
                "Read-only lookup for an exact supplier name. Returns supplier IDs "
                "from the application database."
            ),
            parameters={
                "type": "object",
                "properties": {"supplier_name": {"type": "string"}},
                "required": ["supplier_name"],
                "additionalProperties": False,
            },
            handler=lambda arguments: find_supplier(
                str(arguments["supplier_name"]), settings
            ),
        ),
        AgentTool(
            name="find_product_by_barcode",
            description=(
                "Read-only exact barcode lookup. Preserve leading zeroes; do not "
                "invent or normalize a barcode."
            ),
            parameters={
                "type": "object",
                "properties": {"barcode": {"type": "string"}},
                "required": ["barcode"],
                "additionalProperties": False,
            },
            handler=lambda arguments: find_product_by_barcode(
                str(arguments["barcode"]), settings
            ),
        ),
        AgentTool(
            name="find_supplier_product_code",
            description=(
                "Read-only exact supplier SKU lookup for a known supplier ID. "
                "Preserve punctuation and leading zeroes."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "supplier_id": {"type": "integer"},
                    "supplier_code": {"type": "string"},
                },
                "required": ["supplier_id", "supplier_code"],
                "additionalProperties": False,
            },
            handler=lambda arguments: find_supplier_product_code(
                int(arguments["supplier_id"]),
                str(arguments["supplier_code"]),
                settings,
            ),
        ),
        AgentTool(
            name="find_product_by_exact_name",
            description=(
                "Read-only exact normalized product-name lookup. Similar names are "
                "not considered matches."
            ),
            parameters={
                "type": "object",
                "properties": {"product_name": {"type": "string"}},
                "required": ["product_name"],
                "additionalProperties": False,
            },
            handler=lambda arguments: find_product_by_exact_name(
                str(arguments["product_name"]), settings
            ),
        ),
        AgentTool(
            name="check_invoice_duplicate",
            description=(
                "Read-only duplicate check using supplier ID plus invoice number. "
                "Use this before any posting proposal."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "supplier_id": {"type": "integer"},
                    "invoice_number": {"type": "string"},
                },
                "required": ["supplier_id", "invoice_number"],
                "additionalProperties": False,
            },
            handler=lambda arguments: check_duplicate(
                int(arguments["supplier_id"]),
                str(arguments["invoice_number"]),
                settings,
            ),
        ),
    )
