"""Read-only inventory and invoice-history rows for the Streamlit tables."""

from __future__ import annotations

from invoice_app.database import DatabaseSettings, connect
from invoice_app.invoice_models import CatalogProduct, normalize_identifier
from invoice_app.storage.sql_store import select_limited, validate_identifier_collisions
from invoice_app.storage.base import StorageError


class InventoryViewError(RuntimeError):
    """A read-only table could not be loaded from the selected source."""


def _decimal_text(value: object | None) -> str:
    return "—" if value is None else str(value)


def load_inventory(
    settings: DatabaseSettings | None = None,
    *,
    limit: int = 200,
) -> list[dict[str, object]]:
    """Show active products without exposing SQL or changing stock."""

    if not 1 <= limit <= 500:
        raise ValueError("Inventory row limit must be between 1 and 500.")
    try:
        with connect(settings) as connection:
            cursor = connection.cursor()
            validate_identifier_collisions(cursor)
            select_limited(cursor,
                "InternalSKU, ProductName, Barcode, QuantityOnHand, PurchaseCost, SellingPrice",
                "FROM dbo.Products WHERE IsActive = 1 "
                "ORDER BY ProductName, ProductId",
                limit,
            )
            rows = cursor.fetchall()
    except Exception as error:
        message = str(error) if isinstance(error, StorageError) else "Inventory could not be loaded. Check the selected source, setup and file locks."
        raise InventoryViewError(message) from error
    return [
        {
            "Internal SKU": row[0],
            "Product": row[1],
            "Barcode": row[2] or "—",
            "On hand": _decimal_text(row[3]),
            "Purchase cost (JOD)": _decimal_text(row[4]),
            "Selling price (JOD)": _decimal_text(row[5]),
        }
        for row in rows
    ]


def search_catalog_products(
    search_text: str,
    settings: DatabaseSettings | None = None,
    *,
    limit: int = 30,
) -> list[CatalogProduct]:
    """Search a bounded set of active catalog products for invoice mapping."""

    search = search_text.strip()
    if len(search) < 2:
        return []
    if not 1 <= limit <= 100:
        raise ValueError("Catalog search limit must be between 1 and 100.")

    key = normalize_identifier(search)
    try:
        with connect(settings) as connection:
            cursor = connection.cursor()
            validate_identifier_collisions(cursor)
            cursor.execute("SELECT ProductId, InternalSKU, ProductName, Barcode, QuantityOnHand, PurchaseCost "
                           "FROM dbo.Products WHERE IsActive = 1 ORDER BY ProductName, ProductId")
            rows = []
            for row in cursor:
                if any(key in normalize_identifier(row[column]) for column in (1, 2, 3)):
                    rows.append(row)
                    if len(rows) == limit:
                        break
    except Exception as error:
        message = str(error) if isinstance(error, StorageError) else "Catalog search could not be completed in the selected inventory source."
        raise InventoryViewError(message) from error

    return [CatalogProduct(int(row[0]), row[1], row[2], row[3],
                           None if row[4] is None else str(row[4]),
                           None if row[5] is None else str(row[5])) for row in rows]


def load_invoice_history(
    settings: DatabaseSettings | None = None,
    *,
    limit: int = 200,
) -> list[dict[str, object]]:
    """Show recent recorded outcomes, including duplicates and quarantine."""

    if not 1 <= limit <= 500:
        raise ValueError("History row limit must be between 1 and 500.")
    try:
        with connect(settings) as connection:
            cursor = connection.cursor()
            select_limited(cursor,
                "i.InvoiceId, i.SupplierNameText, i.InvoiceNumber, "
                "i.InvoiceDate, i.Status, i.DuplicateOfInvoiceId, i.UploadedAt, "
                "(SELECT COUNT(*) FROM dbo.InvoiceLines AS l WHERE l.InvoiceId = i.InvoiceId), "
                "(SELECT COUNT(*) FROM dbo.ProcessingIssues AS p WHERE p.InvoiceId = i.InvoiceId)",
                "FROM dbo.Invoices AS i ORDER BY i.InvoiceId DESC",
                limit,
            )
            rows = cursor.fetchall()
    except Exception as error:
        raise InventoryViewError("Invoice history could not be loaded from the selected inventory source.") from error
    return [
        {
            "ID": int(row[0]),
            "Supplier": row[1] or "—",
            "Invoice number": row[2] or "—",
            "Invoice date": str(row[3]) if row[3] else "—",
            "Status": row[4],
            "Duplicate of": int(row[5]) if row[5] is not None else None,
            "Uploaded (UTC)": str(row[6]).replace("T", " ")[:16] if row[6] else "—",
            "Lines": int(row[7]),
            "Issues": int(row[8]),
        }
        for row in rows
    ]


def load_invoice_details(
    invoice_id: int,
    settings: DatabaseSettings | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Read line items and issue reasons for one selected history row."""

    if invoice_id < 1:
        raise ValueError("Invoice ID must be positive.")
    try:
        with connect(settings) as connection:
            cursor = connection.cursor()
            cursor.execute(
                "SELECT l.LineNumber, l.RawProductName, p.ProductId, p.ProductName, "
                "p.InternalSKU, l.SupplierItemCode, l.Barcode, l.Quantity, "
                "l.UnitPurchaseCost, l.Status "
                "FROM dbo.InvoiceLines AS l "
                "LEFT JOIN dbo.Products AS p ON p.ProductId = l.ProductId "
                "WHERE l.InvoiceId = ? ORDER BY l.LineNumber",
                invoice_id,
            )
            line_rows = cursor.fetchall()
            cursor.execute(
                "SELECT IssueType, Description, Status "
                "FROM dbo.ProcessingIssues WHERE InvoiceId = ? "
                "ORDER BY ProcessingIssueId",
                invoice_id,
            )
            issue_rows = cursor.fetchall()
    except Exception as error:
        raise InventoryViewError("Invoice details could not be loaded from the selected inventory source.") from error
    lines = [
        {
            "Line": int(row[0]),
            "Invoice description": row[1],
            "Product ID": int(row[2]) if row[2] is not None else None,
            "Catalog product": row[3] or "—",
            "Internal SKU": row[4] or "—",
            "Supplier code": row[5] or "—",
            "Barcode": row[6] or "—",
            "Quantity posted": _decimal_text(row[7]),
            "Unit cost (JOD)": _decimal_text(row[8]),
            "Status": row[9],
        }
        for row in line_rows
    ]
    issues = [
        {"Type": row[0], "Reason": row[1], "Status": row[2]}
        for row in issue_rows
    ]
    return lines, issues
