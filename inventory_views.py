"""Read-only inventory and invoice-history rows for the Streamlit tables."""

from __future__ import annotations

from database import DatabaseSettings, connect


class InventoryViewError(RuntimeError):
    """A read-only table could not be loaded from SQL Server."""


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
            cursor.execute(
                "SELECT TOP (?) InternalSKU, ProductName, Barcode, "
                "QuantityOnHand, PurchaseCost, SellingPrice "
                "FROM dbo.Products WHERE IsActive = 1 "
                "ORDER BY ProductName, ProductId",
                limit,
            )
            rows = cursor.fetchall()
    except Exception as error:
        raise InventoryViewError("Inventory could not be loaded from SQL Server.") from error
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


def load_invoice_history(
    settings: DatabaseSettings | None = None,
    *,
    limit: int = 200,
) -> list[dict[str, object]]:
    """Show recent automatic outcomes, including duplicates and quarantine."""

    if not 1 <= limit <= 500:
        raise ValueError("History row limit must be between 1 and 500.")
    try:
        with connect(settings) as connection:
            cursor = connection.cursor()
            cursor.execute(
                "SELECT TOP (?) i.InvoiceId, i.SupplierNameText, i.InvoiceNumber, "
                "i.InvoiceDate, i.Status, i.DuplicateOfInvoiceId, i.UploadedAt, "
                "(SELECT COUNT(*) FROM dbo.InvoiceLines AS l WHERE l.InvoiceId = i.InvoiceId), "
                "(SELECT COUNT(*) FROM dbo.ProcessingIssues AS p WHERE p.InvoiceId = i.InvoiceId) "
                "FROM dbo.Invoices AS i ORDER BY i.InvoiceId DESC",
                limit,
            )
            rows = cursor.fetchall()
    except Exception as error:
        raise InventoryViewError("Invoice history could not be loaded from SQL Server.") from error
    return [
        {
            "ID": int(row[0]),
            "Supplier": row[1] or "—",
            "Invoice number": row[2] or "—",
            "Invoice date": row[3].isoformat() if row[3] else "—",
            "Status": row[4],
            "Duplicate of": int(row[5]) if row[5] is not None else None,
            "Uploaded (UTC)": row[6].strftime("%Y-%m-%d %H:%M") if row[6] else "—",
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
                "SELECT l.LineNumber, l.RawProductName, p.InternalSKU, "
                "l.SupplierItemCode, l.Barcode, l.Quantity, l.UnitPurchaseCost, l.Status "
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
        raise InventoryViewError("Invoice details could not be loaded from SQL Server.") from error
    lines = [
        {
            "Line": int(row[0]),
            "Product": row[1],
            "Internal SKU": row[2] or "—",
            "Supplier code": row[3] or "—",
            "Barcode": row[4] or "—",
            "Quantity": _decimal_text(row[5]),
            "Unit cost (JOD)": _decimal_text(row[6]),
            "Status": row[7],
        }
        for row in line_rows
    ]
    issues = [
        {"Type": row[0], "Reason": row[1], "Status": row[2]}
        for row in issue_rows
    ]
    return lines, issues
