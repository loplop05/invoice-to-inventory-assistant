"""Deterministic, read-only inventory lookup services."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
import re
import unicodedata
from typing import Any

from invoice_app.database import DatabaseSettings, connect
from invoice_app.invoice_agent import ToolCallRecord
from invoice_app.invoice_models import CatalogCheck, CatalogProduct, InvoiceProposal, ProductMatch
from invoice_app.storage.sql_store import identifier_matches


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
            "FROM dbo.Suppliers",
        )
        return [
            {"supplier_id": row[0], "supplier_name": row[2]}
            for row in identifier_matches([(r[0], r[1].strip(), r[1]) for r in cursor], 1, supplier_name.strip(), "Supplier name")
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
            "QuantityOnHand, PurchaseCost, SellingPrice, IsActive "
            "FROM dbo.Products",
        )
        rows = identifier_matches(cursor, 3, barcode, "Barcode")
        if rows and not rows[0][7]:
            from invoice_app.storage.base import StorageError
            raise StorageError("The matching barcode belongs to an inactive product.")
        return [_product_row(row) for row in rows]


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
            "spc.SupplierSKU, p.IsActive "
            "FROM dbo.SupplierProductCodes AS spc "
            "JOIN dbo.Products AS p ON p.ProductId = spc.ProductId "
            "WHERE spc.SupplierId = ?",
            supplier_id,
        )
        results = []
        for row in identifier_matches(cursor, 7, supplier_code, "Supplier SKU"):
            if not row[8]:
                from invoice_app.storage.base import StorageError
                raise StorageError("The matching supplier SKU belongs to an inactive product.")
            product = _product_row(row)
            product["supplier_sku"] = row[7]
            results.append(product)
        return results


def find_product_by_exact_name(
    product_name: str,
    settings: DatabaseSettings | None = None,
) -> list[dict[str, Any]]:
    """Find active products whose normalized names are exactly equal."""

    return find_products_by_exact_names([product_name], settings).get(
        normalize_product_name(product_name), []
    )


def group_exact_names(rows, names):
    """Keep every exact candidate for requested names, using the Python policy.

    Stream rows once instead of retaining the whole catalog. SQL collation cannot
    substitute for NFKC/casefold/ASCII-token normalization (including ambiguity).
    """
    matches = {normalize_product_name(name): [] for name in names}
    for row in rows:
        key = normalize_product_name(str(row[2]))
        if key in matches:
            matches[key].append(row)
    return matches


def find_products_by_exact_names(
    product_names: list[str], settings: DatabaseSettings | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """One streaming catalog read for all name fallbacks in this review pass."""
    names = [name for name in product_names if normalize_product_name(name)]
    if not names:
        return {}
    with connect(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT ProductId, InternalSKU, ProductName, Barcode, "
            "QuantityOnHand, PurchaseCost, SellingPrice "
            "FROM dbo.Products WHERE IsActive = 1"
        )
        return {key: [_product_row(row) for row in rows]
                for key, rows in group_exact_names(cursor, names).items()}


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
        "SELECT InvoiceId, SupplierId, InvoiceNumber, Status, UploadedAt FROM dbo.Invoices "
        "WHERE SupplierId = ? AND Status = 'Processed'"
    )
    parameters: list[Any] = [supplier_id]
    if exclude_invoice_id is not None:
        query += " AND InvoiceId <> ?"
        parameters.append(exclude_invoice_id)
    query += " ORDER BY InvoiceId"

    with connect(settings) as connection:
        cursor = connection.cursor()
        cursor.execute(query, parameters)
        rows = identifier_matches(cursor, 2, invoice_number, "Processed invoice number")
        row = rows[0] if rows else None

    if row is None:
        return {"is_duplicate": False, "existing_invoice": None}
    return {
        "is_duplicate": True,
        "existing_invoice": {
            "invoice_id": row[0],
            "supplier_id": row[1],
            "invoice_number": row[2],
            "status": row[3],
            "uploaded_at": (row[4].isoformat() if hasattr(row[4], "isoformat") else str(row[4])) if row[4] else None,
        },
    }


def match_products(
    supplier_products: tuple[CatalogProduct, ...], barcode_products: tuple[CatalogProduct, ...],
    name_products: tuple[CatalogProduct, ...] = (), *, sku: str = "", barcode: str = "",
    name: str = "", lookup_errors: tuple[str, ...] = (),
) -> ProductMatch:
    """Pure matching policy; callers supply either read-only or locked SQL facts."""
    codes = supplier_products + barcode_products
    ids = {product.product_id for product in codes}
    if len(ids) > 1:
        result = ProductMatch("conflict", candidates=codes,
                              issue="has conflicting supplier SKU/barcode matches.")
    elif ids:
        kinds, fields = [], []
        if barcode_products:
            kinds.append("barcode")
        if supplier_products:
            kinds.append("supplier SKU")
            fields.append(f"Supplier SKU: {sku}")
        if barcode_products:
            fields.append(f"Barcode: {barcode}")
        result = ProductMatch("matched", " + ".join(kinds), codes[0], (codes[0],), tuple(fields))
    elif len(name_products) > 1:
        result = ProductMatch("ambiguous", candidates=name_products,
                              issue="has more than one exact product-name match.")
    elif name_products:
        result = ProductMatch("matched", "exact product name", name_products[0], name_products,
                              (f"Normalized name: {name}",))
    else:
        result = ProductMatch()
    return replace(result, status="lookup_error", lookup_errors=lookup_errors) if lookup_errors else result


def apply_product_choice(match: ProductMatch, selected_product_id: int | None = None,
                         create_new: bool = False) -> ProductMatch:
    """Apply explicit reviewer intent without overriding exact identifiers or errors."""
    if selected_product_id is not None and create_new is True:
        return replace(match, status="conflict", issue="has conflicting reviewer decisions.")
    if match.status in {"conflict", "lookup_error"}:
        return match
    exact_code = match.product is not None and match.match_type != "exact product name"
    if selected_product_id is not None:
        if exact_code and selected_product_id != match.product.product_id:
            return replace(match, status="conflict",
                           issue="selection conflicts with its exact supplier SKU or barcode match.")
        return ProductMatch("matched", "reviewer selection", CatalogProduct(selected_product_id))
    if create_new is True:
        if match.status == "matched":
            kind = "product-name" if match.match_type == "exact product name" else "supplier SKU or barcode"
            return replace(match, status="conflict", issue=f"already has an exact {kind} match.")
        if match.status == "unmatched":
            return ProductMatch("new")
    return match


def _catalog_product(product: dict) -> CatalogProduct:
    return CatalogProduct(
        int(product["product_id"]), product["internal_sku"], product["product_name"],
        product.get("barcode"), product.get("quantity_on_hand"), product.get("purchase_cost"),
    )


def check_invoice_catalog(
    proposal: InvoiceProposal, settings: DatabaseSettings | None = None,
) -> CatalogCheck:
    """Run workbench matching in Python, caching identical reads for this pass.

    A reviewer-requested refresh starts a new pass. Approval still rechecks SQL
    inside the existing posting transaction; this cache cannot authorize a write.
    """

    cache: dict[tuple[str, str], ToolCallRecord] = {}
    calls = []

    def lookup(title, function, *arguments):
        name = function.__name__
        key = (name, json.dumps(arguments, ensure_ascii=False))
        if key in cache:
            record = replace(cache[key], cached=True)
        else:
            started = datetime.now(timezone.utc).isoformat()
            result, error = None, None
            try:
                result = function(*arguments, settings=settings)
            except Exception as exception:
                error = str(exception)
            record = ToolCallRecord(
                name=name, arguments={"values": list(arguments)}, result=result, error=error,
                started_at=started, completed_at=datetime.now(timezone.utc).isoformat(),
            )
            cache[key] = record
        calls.append({"title": title, **asdict(record)})
        return record.result, record.error

    supplier_name = (proposal.supplier_name.value or "").strip()
    supplier_id, supplier_error = None, None
    errors = []
    if supplier_name:
        suppliers, supplier_error = lookup("Find supplier", find_supplier, supplier_name)
        suppliers = suppliers or []
        if supplier_error:
            errors.append(f"Supplier lookup failed: {supplier_error}")
        elif len(suppliers) == 1:
            supplier_id = int(suppliers[0]["supplier_id"])
        elif len(suppliers) > 1:
            errors.append("Supplier name matches multiple catalog suppliers; resolve that record before approval.")

    duplicate = None
    invoice_number = proposal.invoice_number.value or ""
    if supplier_id and invoice_number:
        duplicate, error = lookup("Check processed invoice duplicate", check_duplicate, supplier_id, invoice_number)
        if error:
            errors.append(f"Duplicate check failed: {error}")

    line_results, name_items = {}, []
    for item in proposal.items:
        number = item.line_number
        line_errors, code_matches = [], []
        sku = item.supplier_sku.value or ""
        barcode = item.barcode.value or ""
        if sku and supplier_id:
            products, error = lookup(f"Line {number}: look up supplier SKU", find_supplier_product_code, supplier_id, sku)
            if error:
                line_errors.append(error)
            else:
                code_matches.extend(("supplier SKU", _catalog_product(p)) for p in (products or []))
        elif sku and supplier_error:
            line_errors.append(supplier_error)
        if barcode:
            products, error = lookup(f"Line {number}: look up barcode", find_product_by_barcode, barcode)
            if error:
                line_errors.append(error)
            else:
                code_matches.extend(("barcode", _catalog_product(p)) for p in (products or []))

        supplier_products = tuple(p for kind, p in code_matches if kind == "supplier SKU")
        barcode_products = tuple(p for kind, p in code_matches if kind == "barcode")
        match = match_products(supplier_products, barcode_products, sku=sku, barcode=barcode,
                               lookup_errors=tuple(line_errors))
        if match.status == "unmatched" and (item.product_name.value or "").strip():
            name_items.append(item)
        line_results[number] = match

    if name_items:
        names = list(dict.fromkeys(item.product_name.value.strip() for item in name_items))
        candidates, error = lookup("Batch exact product-name lookup", find_products_by_exact_names, names)
        for item in name_items:
            name = item.product_name.value.strip()
            products = (candidates or {}).get(normalize_product_name(name), [])
            line_results[item.line_number] = match_products(
                (), (), tuple(_catalog_product(p) for p in products), name=name,
                lookup_errors=(error,) if error else (),
            )

    return CatalogCheck(supplier_id, duplicate, line_results, errors, calls)
