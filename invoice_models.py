"""Structured invoice data and deterministic checks for the invoice agent."""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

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
    items: list[InvoiceLineProposal]
    issues: list[str] = Field(
        description="Problems the model noticed. Use an empty list when none are reported."
    )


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


def _parse_decimal(value: str, label: str, issues: list[str]) -> Decimal | None:
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        issues.append(f"{label} is not a valid decimal value.")
        return None


def validate_invoice_proposal(proposal: InvoiceProposal) -> list[str]:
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

    if _field_label_has_value(proposal.invoice_date):
        try:
            date.fromisoformat(proposal.invoice_date.value or "")
        except ValueError:
            issues.append("invoice date must use ISO format YYYY-MM-DD.")

    if not proposal.items:
        issues.append("invoice has no line items.")

    seen_line_numbers: set[int] = set()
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

        if _field_label_has_value(item.quantity):
            quantity = _parse_decimal(item.quantity.value or "", f"{prefix} quantity", issues)
            if quantity is not None and quantity <= 0:
                issues.append(f"{prefix} quantity must be positive.")

        if _field_label_has_value(item.unit_purchase_cost):
            cost = _parse_decimal(
                item.unit_purchase_cost.value or "",
                f"{prefix} unit purchase cost",
                issues,
            )
            if cost is not None and cost < 0:
                issues.append(f"{prefix} unit purchase cost cannot be negative.")

    return issues
