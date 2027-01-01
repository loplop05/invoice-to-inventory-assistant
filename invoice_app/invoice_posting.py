"""Atomic, deterministic invoice posting services."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from invoice_app.database import DatabaseConfigurationError, DatabaseSettings, connect
from invoice_app.inventory_lookup import (
    normalize_product_name, group_exact_names, match_products, apply_product_choice,
)
from invoice_app.inventory_service import generate_internal_sku
from invoice_app.invoice_models import (
    CatalogProduct, InvoiceApproval, InvoiceLineProposal, InvoiceProposal,
    validate_invoice_approval, validate_invoice_proposal, normalize_identifier,
)
from invoice_app.source_validation import validate_source_file
from invoice_app.access import require_permission
from invoice_app.review_drafts import lock_pending, finish_draft, terminal_path
from invoice_app.storage.sql_store import LocalCursor, insert_returning, lock_hint, identifier_matches, validate_identifier_collisions
from invoice_app.storage.base import StorageError


class InvoicePostingError(RuntimeError):
    """A posting failure that must leave inventory unchanged."""


@dataclass(frozen=True)
class PostingResult:
    """The committed result of one invoice posting attempt."""

    invoice_id: int
    status: str
    duplicate_of_invoice_id: int | None
    line_count: int
    created_internal_skus: tuple[str, ...]


def post_invoice(
    proposal: InvoiceProposal,
    *,
    original_file_name: str,
    stored_file_path: str,
    settings: DatabaseSettings | None = None,
    approval: InvoiceApproval | None = None,
    draft_id: str | None = None,
    draft_version: int | None = None,
) -> PostingResult:
    """Post a complete valid invoice, or roll back every database change."""

    require_permission("post")
    require_permission("review")
    approval_issues = validate_invoice_approval(proposal, approval)
    if approval_issues:
        raise InvoicePostingError("; ".join(approval_issues))
    if draft_id is None:
        raise InvoicePostingError("Save and load a durable review draft before posting.")
    # Snapshot reviewer choices before reading the source or opening SQL.
    selected_products = dict(approval.selected_products)
    create_new_lines = set(approval.create_new_line_numbers)
    validation_issues = validate_invoice_proposal(proposal)
    validation_issues.extend(validate_source_file(proposal, stored_file_path))
    if validation_issues:
        raise InvoicePostingError(
            "Invoice is not safe to post: " + "; ".join(validation_issues)
        )

    supplier_name = _required_text(proposal.supplier_name.value)
    invoice_number = proposal.invoice_number.value or ""  # Required above; store its original spelling/spacing.
    invoice_date = _parse_invoice_date(proposal.invoice_date.value)

    try:
        connection = connect(settings)
    except (StorageError, DatabaseConfigurationError) as error:
        raise InvoicePostingError(str(error)) from None
    try:
        cursor = connection.cursor()
        draft = lock_pending(cursor, draft_id, draft_version, path=stored_file_path,
                             proposal=proposal, approval=approval, settings=settings)
        validate_identifier_collisions(cursor, lock=True)
        original_file_name = draft.original_name
        stored_file_path = terminal_path(draft, "Processed")
        supplier_id = _get_or_create_supplier(cursor, supplier_name)
        duplicate = _find_duplicate(cursor, supplier_id, invoice_number)
        if duplicate is not None:
            duplicate_id = _record_duplicate(
                cursor,
                supplier_id=supplier_id,
                supplier_name=supplier_name,
                invoice_number=invoice_number,
                invoice_date=invoice_date,
                original_file_name=original_file_name,
                stored_file_path=stored_file_path,
                duplicate_of_invoice_id=duplicate[0],
            )
            finish_draft(cursor, draft, duplicate_id, "Duplicate", stored_file_path, duplicate_of_invoice_id=duplicate[0])
            connection.commit()
            return PostingResult(
                invoice_id=duplicate_id,
                status="Duplicate",
                duplicate_of_invoice_id=duplicate[0],
                line_count=0,
                created_internal_skus=(),
            )

        invoice_id = _insert_processing_invoice(
            cursor,
            supplier_id=supplier_id,
            supplier_name=supplier_name,
            invoice_number=invoice_number,
            invoice_date=invoice_date,
            original_file_name=original_file_name,
            stored_file_path=stored_file_path,
        )

        # Lazy, transaction-local name facts; no workbench or stock cache is used.
        name_matches = None

        def find_names(name):
            nonlocal name_matches
            if name_matches is None:
                name_matches = _load_name_matches(
                    cursor, [item.product_name.value for item in proposal.items]
                )
            return name_matches.get(normalize_product_name(name), [])

        created_skus: list[str] = []
        for item in proposal.items:
            quantity = _required_decimal(item.quantity.value, "quantity")
            unit_cost = _required_decimal(item.unit_purchase_cost.value, "unit purchase cost")
            product_id, created_sku = _resolve_product(
                cursor,
                connection,
                supplier_id=supplier_id,
                item=item,
                selected_product_id=selected_products.get(item.line_number),
                create_new=item.line_number in create_new_lines,
                find_names=find_names,
            )
            if created_sku is not None:
                created_skus.append(created_sku)
                if name_matches is not None:
                    name_matches.setdefault(normalize_product_name(item.product_name.value), []).append(
                        (product_id, created_sku, item.product_name.value)
                    )

            stock_delta = "decimal_add(QuantityOnHand, ?)" if isinstance(cursor, LocalCursor) else "QuantityOnHand + ?"
            cursor.execute(
                "UPDATE dbo.Products "
                f"SET QuantityOnHand = {stock_delta}, PurchaseCost = ? "
                "WHERE ProductId = ? AND IsActive = 1",
                quantity,
                unit_cost,
                product_id,
            )
            if cursor.rowcount != 1:
                raise InvoicePostingError(
                    f"Product {product_id} could not be updated for line {item.line_number}."
                )

            cursor.execute(
                "INSERT INTO dbo.InvoiceLines "
                "(InvoiceId, LineNumber, ProductId, RawProductName, "
                "SupplierItemCode, Barcode, Quantity, UnitPurchaseCost, Status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Posted')",
                invoice_id,
                item.line_number,
                product_id,
                _required_text(item.product_name.value),
                _optional_text(item.supplier_sku.value),
                _optional_text(item.barcode.value),
                quantity,
                unit_cost,
            )

            supplier_sku = _optional_text(item.supplier_sku.value)
            if supplier_sku is not None:
                _save_supplier_mapping(
                    cursor,
                    supplier_id=supplier_id,
                    product_id=product_id,
                    supplier_sku=supplier_sku,
                    source_invoice_id=invoice_id,
                )

        cursor.execute(
            "UPDATE dbo.Invoices SET Status = 'Processed' WHERE InvoiceId = ?",
            invoice_id,
        )
        if cursor.rowcount != 1:
            raise InvoicePostingError(f"Invoice {invoice_id} could not be marked processed.")

        finish_draft(cursor, draft, invoice_id, "Processed", stored_file_path,
                     line_count=len(proposal.items), created_internal_skus=tuple(created_skus))
        connection.commit()
        return PostingResult(
            invoice_id=invoice_id,
            status="Processed",
            duplicate_of_invoice_id=None,
            line_count=len(proposal.items),
            created_internal_skus=tuple(created_skus),
        )
    except Exception as error:
        try:
            connection.rollback()
        except Exception:
            pass
        if isinstance(error, InvoicePostingError):
            raise
        if isinstance(error, StorageError):
            raise InvoicePostingError(str(error)) from error
        raise InvoicePostingError(
            "Posting did not return a confirmed result. Reload the saved draft before retrying; the file remains staged."
        ) from error
    finally:
        connection.close()


def _get_or_create_supplier(cursor: Any, supplier_name: str) -> int:
    cursor.execute(
        f"SELECT SupplierId, SupplierName FROM dbo.Suppliers{lock_hint(cursor)}",
    )
    rows = identifier_matches([(r[0], r[1].strip()) for r in cursor], 1, supplier_name.strip(), "Supplier name")
    row = rows[0] if rows else None
    if row is not None:
        return int(row[0])

    return insert_returning(cursor, "Suppliers", "SupplierName", "?", "SupplierId", supplier_name)


def _find_duplicate(cursor: Any, supplier_id: int, invoice_number: str) -> tuple[int, str] | None:
    cursor.execute(
        f"SELECT InvoiceId, Status, InvoiceNumber FROM dbo.Invoices{lock_hint(cursor)} "
        "WHERE SupplierId = ? AND Status = 'Processed' "
        "ORDER BY InvoiceId",
        supplier_id,
    )
    rows = identifier_matches(cursor, 2, invoice_number, "Processed invoice number")
    row = rows[0] if rows else None
    return None if row is None else (int(row[0]), str(row[1]))


def _record_duplicate(
    cursor: Any,
    *,
    supplier_id: int,
    supplier_name: str,
    invoice_number: str,
    invoice_date: date,
    original_file_name: str,
    stored_file_path: str,
    duplicate_of_invoice_id: int,
) -> int:
    return insert_returning(cursor, "Invoices",
        "SupplierId, SupplierNameText, InvoiceNumber, InvoiceDate, "
        "OriginalFileName, StoredFilePath, Status, DuplicateOfInvoiceId",
        "?, ?, ?, ?, ?, ?, 'Duplicate', ?", "InvoiceId",
        supplier_id,
        supplier_name,
        invoice_number,
        invoice_date,
        original_file_name,
        stored_file_path,
        duplicate_of_invoice_id,
    )


def _insert_processing_invoice(
    cursor: Any,
    *,
    supplier_id: int,
    supplier_name: str,
    invoice_number: str,
    invoice_date: date,
    original_file_name: str,
    stored_file_path: str,
) -> int:
    return insert_returning(cursor, "Invoices",
        "SupplierId, SupplierNameText, InvoiceNumber, InvoiceDate, OriginalFileName, StoredFilePath, Status",
        "?, ?, ?, ?, ?, ?, 'Processing'", "InvoiceId",
        supplier_id,
        supplier_name,
        invoice_number,
        invoice_date,
        original_file_name,
        stored_file_path,
    )


def _resolve_product(
    cursor: Any,
    connection: Any,
    *,
    supplier_id: int,
    item: InvoiceLineProposal,
    selected_product_id: int | None = None,
    create_new: bool = False,
    find_names=None,
) -> tuple[int, str | None]:
    supplier_sku = _optional_text(item.supplier_sku.value)
    barcode = _optional_text(item.barcode.value)
    product_name = _required_text(item.product_name.value)

    # These independent locked reads must never use the workbench's cached facts.
    supplier_matches = tuple(CatalogProduct(int(row[0]), row[1]) for row in
                             _find_by_supplier_sku(cursor, supplier_id, supplier_sku)) if supplier_sku else ()
    barcode_matches = tuple(CatalogProduct(int(row[0]), row[1]) for row in
                            _find_by_barcode(cursor, barcode)) if barcode else ()
    match = match_products(supplier_matches, barcode_matches)
    if match.status == "unmatched" and selected_product_id is None:
        rows = (find_names(product_name) if find_names is not None else
                _load_name_matches(cursor, [product_name]).get(normalize_product_name(product_name), []))
        names = tuple(CatalogProduct(int(row[0]), row[1], row[2])
                      for row in rows)
        match = match_products((), (), names)
    decision = apply_product_choice(match, selected_product_id, create_new)
    if decision.status == "matched":
        if selected_product_id is not None and barcode is not None:
            _set_barcode_if_empty(cursor, selected_product_id, barcode, item.line_number)
        return _use_existing_product(cursor, decision.product.product_id, barcode, item.line_number)
    if decision.status != "new":
        reason = decision.issue or "has no catalog match. Select a product or approve creating a new product."
        raise InvoicePostingError(f"Line {item.line_number} {reason}")

    internal_sku = generate_internal_sku(connection)
    product_id = insert_returning(cursor, "Products",
        "InternalSKU, ProductName, Barcode, QuantityOnHand, PurchaseCost, IsActive",
        "?, ?, ?, 0, NULL, 1", "ProductId",
        internal_sku,
        product_name,
        barcode,
    )
    return product_id, internal_sku


def _use_existing_product(
    cursor: Any, product_id: int, barcode: str | None, line_number: int,
) -> tuple[int, None]:
    product = _find_active_product(cursor, product_id)
    if product is None:
        raise InvoicePostingError(
            f"The selected catalog product for line {line_number} is no longer active."
        )
    if barcode is not None and product[1] and normalize_identifier(product[1]) != normalize_identifier(barcode):
        raise InvoicePostingError(
            f"The catalog product for line {line_number} already has a different barcode."
        )
    return product_id, None


def _find_active_product(cursor: Any, product_id: int) -> tuple[Any, ...] | None:
    cursor.execute(
        f"SELECT ProductId, Barcode FROM dbo.Products{lock_hint(cursor)} "
        "WHERE ProductId = ? AND IsActive = 1",
        product_id,
    )
    return cursor.fetchone()


def _set_barcode_if_empty(
    cursor: Any,
    product_id: int,
    barcode: str,
    line_number: int,
) -> None:
    product = _find_active_product(cursor, product_id)
    if product is None:
        raise InvoicePostingError(
            f"The selected catalog product for line {line_number} is no longer active."
        )
    existing_barcode = product[1]
    if existing_barcode and normalize_identifier(existing_barcode) != normalize_identifier(barcode):
        raise InvoicePostingError(
            f"The selected catalog product for line {line_number} already has a different barcode."
        )
    if not existing_barcode:
        cursor.execute(
            "UPDATE dbo.Products SET Barcode = ? "
            "WHERE ProductId = ? AND IsActive = 1 AND Barcode IS NULL",
            barcode,
            product_id,
        )
        if cursor.rowcount != 1:
            raise InvoicePostingError(
                f"The barcode for line {line_number} could not be assigned to the selected product."
            )


def _find_by_supplier_sku(cursor: Any, supplier_id: int, supplier_sku: str) -> list[tuple[Any, ...]]:
    cursor.execute(
        "SELECT p.ProductId, p.InternalSKU, spc.SupplierSKU "
        f"FROM dbo.SupplierProductCodes AS spc{lock_hint(cursor)} "
        f"JOIN dbo.Products AS p{lock_hint(cursor)} "
        "ON p.ProductId = spc.ProductId "
        "WHERE spc.SupplierId = ?",
        supplier_id,
    )
    return identifier_matches(cursor, 2, supplier_sku, "Supplier SKU")


def _find_by_barcode(cursor: Any, barcode: str) -> list[tuple[Any, ...]]:
    cursor.execute(
        f"SELECT ProductId, InternalSKU, Barcode FROM dbo.Products{lock_hint(cursor)}",
    )
    return identifier_matches(cursor, 2, barcode, "Barcode")


def _load_name_matches(cursor: Any, product_names: list[str]) -> dict[str, list]:
    cursor.execute(
        "SELECT ProductId, InternalSKU, ProductName "
        f"FROM dbo.Products{lock_hint(cursor)} WHERE IsActive = 1"
    )
    return group_exact_names(cursor, product_names)


def _save_supplier_mapping(
    cursor: Any,
    *,
    supplier_id: int,
    product_id: int,
    supplier_sku: str,
    source_invoice_id: int,
) -> None:
    cursor.execute(f"SELECT SupplierProductCodeId, ProductId, SupplierSKU FROM dbo.SupplierProductCodes{lock_hint(cursor)} WHERE SupplierId = ?", supplier_id)
    existing = identifier_matches(cursor, 2, supplier_sku, "Supplier SKU")
    if existing:
        if int(existing[0][1]) != product_id:
            raise InvoicePostingError("The supplier SKU already maps to another product; nothing was merged.")
        return  # Keep its original spelling and successful source provenance.
    cursor.execute(
        "INSERT INTO dbo.SupplierProductCodes "
        "(SupplierId, ProductId, SupplierSKU, SourceInvoiceId) "
        "VALUES (?, ?, ?, ?)",
        supplier_id,
        product_id,
        supplier_sku,
        source_invoice_id,
    )


def _required_text(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        raise InvoicePostingError("A required invoice value is missing.")
    return text


def _optional_text(value: str | None) -> str | None:
    # Item identifiers retain their source spelling, punctuation and spacing.
    return value if value and value.strip() else None


def _required_decimal(value: str | None, label: str) -> Decimal:
    text = _required_text(value)
    try:
        return Decimal(text)
    except Exception as error:
        raise InvoicePostingError(f"{label} is not a valid decimal value.") from error


def _parse_invoice_date(value: str | None) -> date:
    try:
        return date.fromisoformat(_required_text(value))
    except ValueError as error:
        raise InvoicePostingError("Invoice date must use YYYY-MM-DD.") from error
