"""Structured invoice data and deterministic checks for the invoice agent."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field


class AgentModel(BaseModel):
    """Base model that rejects fields the agent did not define."""

    model_config = ConfigDict(extra="forbid")


class EvidenceField(AgentModel):
    """One extracted value together with its source evidence."""

    value: str | None = Field(
        description="The extracted value as text, or null when it is not present."
    )
    confidence: float | None = Field(
        description="The model's recorded confidence from 0 to 1, or null when absent."
    )
    evidence: str = Field(
        description="A short quote or description from the invoice supporting the value."
    )
    page: int | None = Field(
        description="The one-based source page for the evidence, or null when absent."
    )


MatchType = Literal["barcode", "supplier_sku", "exact_name", "new", "unresolved"]


class InvoiceLineProposal(AgentModel):
    """One invoice line proposed by the model."""

    line_number: int = Field(description="The one-based invoice line number.")
    product_name: EvidenceField
    supplier_sku: EvidenceField
    barcode: EvidenceField
    quantity: EvidenceField
    unit_purchase_cost: EvidenceField
    match_type: MatchType | None = Field(
        description="A lookup result if known; do not guess when it is unknown."
    )
    matched_product_id: str | None = Field(
        description="An application product identifier returned by a lookup tool, or null."
    )


class InvoiceProposal(AgentModel):
    """The complete structured proposal returned by the invoice agent."""

    supplier_name: EvidenceField
    invoice_number: EvidenceField
    invoice_date: EvidenceField
    subtotal: EvidenceField | None = Field(
        description="The invoice subtotal with evidence, or null when it is not shown."
    )
    tax: EvidenceField | None = Field(
        description="The invoice tax amount with evidence, or null when it is not shown."
    )
    total: EvidenceField | None = Field(
        description="The invoice total with evidence, or null when it is not shown."
    )
    items: list[InvoiceLineProposal]
    issues: list[str] = Field(
        description="Problems the model noticed. Use an empty list when none are reported."
    )


@dataclass(frozen=True)
class InvoiceApproval:
    """Reviewer input, separate from model proposals and suggested match IDs."""

    approved: bool = False
    selected_products: Mapping[int, int] = field(default_factory=dict)
    create_new_line_numbers: tuple[int, ...] = ()


@dataclass(frozen=True)
class CatalogProduct:
    """Catalog identity shared by matching and reviewer search, without UI labels."""

    product_id: int
    internal_sku: str = ""
    product_name: str = ""
    barcode: str | None = None
    quantity_on_hand: str | None = None
    purchase_cost: str | None = None


@dataclass(frozen=True)
class ProductMatch:
    status: Literal["matched", "unmatched", "ambiguous", "conflict", "lookup_error", "new"] = "unmatched"
    match_type: str | None = None
    product: CatalogProduct | None = None
    candidates: tuple[CatalogProduct, ...] = ()
    matching_fields: tuple[str, ...] = ()
    lookup_errors: tuple[str, ...] = ()
    issue: str | None = None


@dataclass(frozen=True)
class CatalogCheck:
    supplier_id: int | None
    duplicate_result: dict | None
    match_results: dict[int, ProductMatch]
    lookup_errors: list[str]
    lookup_calls: list[dict]


def validate_invoice_approval(
    proposal: InvoiceProposal, approval: InvoiceApproval | None,
) -> list[str]:
    """Reject absent approval and malformed or contradictory reviewer choices."""

    if not isinstance(approval, InvoiceApproval) or approval.approved is not True:
        return ["Explicit reviewer approval is required before posting."]
    if not isinstance(approval.selected_products, Mapping) or not isinstance(
        approval.create_new_line_numbers, tuple
    ):
        return ["Reviewer product decisions have an unsupported format."]
    line_numbers = {item.line_number for item in proposal.items}
    selected = approval.selected_products
    new_lines = approval.create_new_line_numbers
    if any(type(number) is not int or number not in line_numbers for number in (*selected, *new_lines)):
        return ["Reviewer decisions must refer to existing invoice line numbers."]
    if any(type(product_id) is not int or product_id < 1 for product_id in selected.values()):
        return ["Selected product IDs must be positive integers."]
    if len(set(new_lines)) != len(new_lines) or set(new_lines).intersection(selected):
        return ["Reviewer decisions conflict: a line cannot select a product and create one, or repeat creation."]
    return []


def _is_ean13(value: str) -> bool:
    """Recognize a 13-digit EAN code only when its check digit is valid."""

    if len(value) != 13 or not value.isascii() or not value.isdecimal():
        return False
    weighted_sum = sum(
        int(digit) * (1 if index % 2 == 0 else 3)
        for index, digit in enumerate(value[:12])
    )
    check_digit = (10 - weighted_sum % 10) % 10
    return check_digit == int(value[-1])


def normalize_identifier(value: str | None) -> str:
    """Comparison key only: preserve zeros, punctuation and every space.

    Never store this key in place of the original identifier/evidence. Casefold
    is shared by all backends instead of relying on database collations.
    """
    return (value or "").casefold()


def normalize_invoice_codes(proposal: InvoiceProposal) -> InvoiceProposal:
    """Put a valid EAN-13 code in barcode, keeping its source evidence."""

    normalized_items: list[InvoiceLineProposal] = []
    for item in proposal.items:
        sku = (item.supplier_sku.value or "").strip()
        barcode = (item.barcode.value or "").strip()
        if _is_ean13(sku) and (not barcode or barcode == sku):
            normalized_items.append(
                item.model_copy(
                    update={
                        "supplier_sku": item.supplier_sku.model_copy(
                            update={"value": None, "confidence": None, "evidence": "", "page": None}
                        ),
                        "barcode": item.supplier_sku,
                    }
                )
            )
        else:
            normalized_items.append(item)
    return proposal.model_copy(update={"items": normalized_items})


def _field_label_has_value(field: EvidenceField) -> bool:
    return field.value is not None and bool(field.value.strip())


def _check_evidence(field: EvidenceField, label: str, issues: list[str]) -> None:
    if not _field_label_has_value(field):
        return

    if not field.evidence.strip():
        issues.append(f"{label} has no source evidence.")
    if field.page is None or field.page < 1:
        issues.append(f"{label} has no valid source page.")
    if field.confidence is not None and not 0 <= field.confidence <= 1:
        issues.append(f"{label} has a confidence outside the range 0 to 1.")


def _require_value(field: EvidenceField, label: str, issues: list[str]) -> None:
    if not _field_label_has_value(field):
        issues.append(f"{label} is missing.")
    _check_evidence(field, label, issues)


def _check_optional_evidence(
    field: EvidenceField | None,
    label: str,
    issues: list[str],
) -> None:
    if field is not None:
        _check_evidence(field, label, issues)


def _parse_decimal(value: str, label: str, issues: list[str]) -> Decimal | None:
    try:
        parsed = Decimal(value)
        if not parsed.is_finite():
            raise ValueError("Non-finite decimal")
        return parsed
    except (InvalidOperation, TypeError, ValueError):
        issues.append(f"{label} is not a valid decimal value.")
        return None


def _within_cent(left: Decimal, right: Decimal) -> bool:
    return abs(left - right) <= Decimal("0.01")


def validate_duplicate_result(
    duplicate_result: Mapping[str, object] | None,
) -> list[str]:
    """Turn a deterministic duplicate lookup result into validation issues."""

    if not duplicate_result or not duplicate_result.get("is_duplicate"):
        return []

    existing = duplicate_result.get("existing_invoice")
    if isinstance(existing, Mapping):
        invoice_id = existing.get("invoice_id")
        invoice_number = existing.get("invoice_number")
        if invoice_id is not None:
            return [
                "invoice is a duplicate of existing invoice "
                f"{invoice_id} ({invoice_number or 'number unavailable'})."
            ]
    return ["invoice is a duplicate of an existing supplier invoice."]


def validate_invoice_proposal(
    proposal: InvoiceProposal,
    duplicate_result: Mapping[str, object] | None = None,
) -> list[str]:
    """Check model output without trusting model confidence as proof."""

    issues: list[str] = [
        f"Agent reported: {issue.strip()}"
        for issue in proposal.issues
        if issue.strip()
    ]

    required_header_fields = (
        ("supplier name", proposal.supplier_name),
        ("invoice number", proposal.invoice_number),
        ("invoice date", proposal.invoice_date),
    )
    for label, field in required_header_fields:
        _require_value(field, label, issues)

    total_fields = (
        ("subtotal", proposal.subtotal),
        ("tax", proposal.tax),
        ("total", proposal.total),
    )
    parsed_totals: dict[str, Decimal] = {}
    for label, field in total_fields:
        _check_optional_evidence(field, label, issues)
        if field is not None and _field_label_has_value(field):
            parsed = _parse_decimal(field.value or "", label, issues)
            if parsed is not None:
                if parsed < 0:
                    issues.append(f"{label} cannot be negative.")
                parsed_totals[label] = parsed

    if _field_label_has_value(proposal.invoice_date):
        try:
            date.fromisoformat(proposal.invoice_date.value or "")
        except ValueError:
            issues.append("invoice date must use ISO format YYYY-MM-DD.")

    if not proposal.items:
        issues.append("invoice has no line items.")

    seen_line_numbers: set[int] = set()
    line_amounts: list[Decimal] = []
    for item in proposal.items:
        if item.line_number < 1:
            issues.append("line number must be positive.")
        if item.line_number in seen_line_numbers:
            issues.append(f"line number {item.line_number} is repeated.")
        seen_line_numbers.add(item.line_number)

        prefix = f"line {item.line_number}"
        _require_value(item.product_name, f"{prefix} product name", issues)
        _require_value(item.quantity, f"{prefix} quantity", issues)
        _require_value(
            item.unit_purchase_cost,
            f"{prefix} unit purchase cost",
            issues,
        )
        _check_evidence(item.supplier_sku, f"{prefix} supplier SKU", issues)
        _check_evidence(item.barcode, f"{prefix} barcode", issues)

        quantity: Decimal | None = None
        if _field_label_has_value(item.quantity):
            quantity = _parse_decimal(item.quantity.value or "", f"{prefix} quantity", issues)
            if quantity is not None and quantity <= 0:
                issues.append(f"{prefix} quantity must be positive.")
            if quantity is not None and (abs(quantity) >= Decimal("1e15")
                                         or quantity != quantity.quantize(Decimal("0.001"))):
                issues.append(f"{prefix} quantity cannot be stored exactly as SQL DECIMAL(18,3).")

        cost: Decimal | None = None
        if _field_label_has_value(item.unit_purchase_cost):
            cost = _parse_decimal(
                item.unit_purchase_cost.value or "",
                f"{prefix} unit purchase cost",
                issues,
            )
            if cost is not None and cost < 0:
                issues.append(f"{prefix} unit purchase cost cannot be negative.")
            if cost is not None and (abs(cost) >= Decimal("1e14")
                                     or cost != cost.quantize(Decimal("0.0001"))):
                issues.append(f"{prefix} unit purchase cost cannot be stored exactly as SQL DECIMAL(18,4).")
        if quantity is not None and quantity > 0 and cost is not None and cost >= 0:
            line_amounts.append(quantity * cost)

    line_sum = sum(line_amounts, Decimal("0"))
    if "subtotal" in parsed_totals and len(line_amounts) == len(proposal.items):
        if not _within_cent(line_sum, parsed_totals["subtotal"]):
            issues.append(
                "line amounts do not match the extracted subtotal "
                f"(lines {line_sum}, subtotal {parsed_totals['subtotal']})."
            )
    if {"subtotal", "tax", "total"}.issubset(parsed_totals):
        expected_total = parsed_totals["subtotal"] + parsed_totals["tax"]
        if not _within_cent(expected_total, parsed_totals["total"]):
            issues.append(
                "subtotal plus tax does not match the extracted total "
                f"(expected {expected_total}, total {parsed_totals['total']})."
            )

    issues.extend(validate_duplicate_result(duplicate_result))

    return issues
