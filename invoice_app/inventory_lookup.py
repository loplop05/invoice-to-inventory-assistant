"""Deterministic, read-only inventory lookup services."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from invoice_app.database import DatabaseSettings, connect


def normalize_product_name(value: str) -> str:
    """Normalize English product names for exact comparison."""

    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.findall(r"[a-z0-9]+", normalized))


def find_supplier(
    supplier_name: str,
    settings: DatabaseSettings | None = None,
) -> list[dict[str, Any]]:
    """Find suppliers by exact trimmed, case-insensitive name."""

    if not supplier_name.strip():
        return []
    with connect(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT SupplierId, SupplierName "
            "FROM dbo.Suppliers "
            "WHERE LOWER(LTRIM(RTRIM(SupplierName))) = LOWER(LTRIM(RTRIM(?)))",
            supplier_name,
        )
        return [
            {"supplier_id": row[0], "supplier_name": row[1]}
            for row in cursor.fetchall()
        ]


def _product_row(row: Any) -> dict[str, Any]:
    return {
        "product_id": row[0],
        "internal_sku": row[1],
        "product_name": row[2],
        "barcode": row[3],
        "quantity_on_hand": str(row[4]) if row[4] is not None else None,
        "purchase_cost": str(row[5]) if row[5] is not None else None,
        "selling_price": str(row[6]) if row[6] is not None else None,
    }


def find_product_by_barcode(
    barcode: str,
    settings: DatabaseSettings | None = None,
) -> list[dict[str, Any]]:
    """Find active products by exact barcode, preserving leading zeroes."""

    if not barcode.strip():
        return []
    with connect(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT ProductId, InternalSKU, ProductName, Barcode, "
            "QuantityOnHand, PurchaseCost, SellingPrice "
            "FROM dbo.Products "
            "WHERE IsActive = 1 AND Barcode = ?",
            barcode.strip(),
        )
        return [_product_row(row) for row in cursor.fetchall()]


def find_supplier_product_code(
    supplier_id: int,
    supplier_code: str,
    settings: DatabaseSettings | None = None,
) -> list[dict[str, Any]]:
    """Find active products by exact supplier-specific SKU."""

    if not supplier_code.strip():
        return []
    with connect(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT p.ProductId, p.InternalSKU, p.ProductName, p.Barcode, "
            "p.QuantityOnHand, p.PurchaseCost, p.SellingPrice, "
            "spc.SupplierSKU "
            "FROM dbo.SupplierProductCodes AS spc "
            "JOIN dbo.Products AS p ON p.ProductId = spc.ProductId "
            "WHERE p.IsActive = 1 AND spc.SupplierId = ? AND spc.SupplierSKU = ?",
            supplier_id,
            supplier_code.strip(),
        )
        results = []
        for row in cursor.fetchall():
            product = _product_row(row)
            product["supplier_sku"] = row[7]
            results.append(product)
        return results


def find_product_by_exact_name(
    product_name: str,
    settings: DatabaseSettings | None = None,
) -> list[dict[str, Any]]:
    """Find active products whose normalized names are exactly equal."""

    normalized_target = normalize_product_name(product_name)
    if not normalized_target:
        return []

    with connect(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT ProductId, InternalSKU, ProductName, Barcode, "
            "QuantityOnHand, PurchaseCost, SellingPrice "
            "FROM dbo.Products "
            "WHERE IsActive = 1"
        )
        return [
            _product_row(row)
            for row in cursor.fetchall()
            if normalize_product_name(row[2]) == normalized_target
        ]


def check_duplicate(
    supplier_id: int,
    invoice_number: str,
    settings: DatabaseSettings | None = None,
    exclude_invoice_id: int | None = None,
) -> dict[str, Any]:
    """Check whether the supplier/invoice pair already exists."""

    if supplier_id < 1 or not invoice_number.strip():
        return {"is_duplicate": False, "existing_invoice": None}

    query = (
        "SELECT TOP 1 InvoiceId, SupplierId, InvoiceNumber, Status, UploadedAt "
        "FROM dbo.Invoices "
        "WHERE SupplierId = ? AND InvoiceNumber = ? AND Status = N'Processed'"
    )
    parameters: list[Any] = [supplier_id, invoice_number.strip()]
    if exclude_invoice_id is not None:
        query += " AND InvoiceId <> ?"
        parameters.append(exclude_invoice_id)
    query += " ORDER BY InvoiceId"

    with connect(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(query, parameters)
        row = cursor.fetchone()

    if row is None:
        return {"is_duplicate": False, "existing_invoice": None}
    return {
        "is_duplicate": True,
        "existing_invoice": {
            "invoice_id": row[0],
            "supplier_id": row[1],
            "invoice_number": row[2],
            "status": row[3],
            "uploaded_at": row[4].isoformat() if row[4] else None,
        },
    }
