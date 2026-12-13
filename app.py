from datetime import datetime
from pathlib import Path
import re
from uuid import uuid4

import streamlit as st

from document_reader import DocumentReadError, read_invoice
from agent_tools import create_inventory_lookup_tools
from database import DatabaseConfigurationError, DatabaseSettings
from invoice_agent import InvoiceAgentError, OpenAIInvoiceAgent
from invoice_models import EvidenceField, InvoiceLineProposal, InvoiceProposal
from invoice_workflow import (
    InvoiceWorkflowError,
    WorkflowResult,
    process_extracted_invoice,
    quarantine_failed_upload,
)
from rag_client import RagSettings, create_rag_context_tool


PROJECT_DIR = Path(__file__).resolve().parent
INBOX_DIR = PROJECT_DIR / "data" / "inbox"
MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}


def _field_text(field: EvidenceField | None) -> str:
    if field is None:
        return "—"
    value = (field.value or "").strip()
    return value if value else "—"


def _line_confidence(item: InvoiceLineProposal) -> float | None:
    scores = [
        field.confidence
        for field in (item.product_name, item.quantity, item.unit_purchase_cost)
        if field.confidence is not None
    ]
    return min(scores) if scores else None


def _header_rows(proposal: InvoiceProposal) -> list[dict[str, object]]:
    fields = (
        ("Supplier", proposal.supplier_name),
        ("Invoice number", proposal.invoice_number),
        ("Invoice date", proposal.invoice_date),
        ("Subtotal", proposal.subtotal),
        ("Tax", proposal.tax),
        ("Total", proposal.total),
    )
    return [
        {
            "Field": label,
            "Value": _field_text(field),
            "Page": field.page if field is not None else None,
            "Confidence": field.confidence if field is not None else None,
            "Evidence": field.evidence or "—" if field is not None else "—",
        }
        for label, field in fields
    ]


def _item_rows(proposal: InvoiceProposal) -> list[dict[str, object]]:
    return [
        {
            "Line": item.line_number,
            "Product": _field_text(item.product_name),
            "Supplier SKU": _field_text(item.supplier_sku),
            "Barcode": _field_text(item.barcode),
            "Quantity": _field_text(item.quantity),
            "Unit cost": _field_text(item.unit_purchase_cost),
            "Match": (item.match_type or "not resolved").replace("_", " "),
            "Page": item.product_name.page,
            "Confidence": _line_confidence(item),
        }
        for item in proposal.items
    ]


def _evidence_rows(proposal: InvoiceProposal) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    header_fields = (
        ("Header", "Supplier", proposal.supplier_name),
        ("Header", "Invoice number", proposal.invoice_number),
        ("Header", "Invoice date", proposal.invoice_date),
        ("Totals", "Subtotal", proposal.subtotal),
        ("Totals", "Tax", proposal.tax),
        ("Totals", "Total", proposal.total),
    )
    for group, label, field in header_fields:
        rows.append(
            {
                "Group": group,
                "Field": label,
                "Page": field.page if field is not None else None,
                "Evidence": field.evidence or "—" if field is not None else "—",
            }
        )

    line_fields = (
        ("Product", "product_name"),
        ("Supplier SKU", "supplier_sku"),
        ("Barcode", "barcode"),
        ("Quantity", "quantity"),
        ("Unit cost", "unit_purchase_cost"),
    )
    for item in proposal.items:
        for label, attribute in line_fields:
            field = getattr(item, attribute)
            rows.append(
                {
                    "Group": f"Line {item.line_number}",
                    "Field": label,
                    "Page": field.page,
                    "Evidence": field.evidence or "—",
                }
            )
    return rows


def _render_agent_result(agent_run: object) -> None:
    proposal = agent_run.proposal
    issues = agent_run.validation_issues

    supplier = _field_text(proposal.supplier_name)
    invoice_number = _field_text(proposal.invoice_number)
    validation_status = "Passed" if not issues else "Issues found"

    summary_columns = st.columns(4)
    with summary_columns[0]:
        st.metric("Supplier", supplier)
    with summary_columns[1]:
        st.metric("Invoice", invoice_number)
    with summary_columns[2]:
        st.metric("Line items", len(proposal.items))
    with summary_columns[3]:
        st.metric("Validation", validation_status)

    if issues:
        st.warning(
            "This proposal was quarantined automatically; no inventory changes were made."
        )
        for issue in issues:
            st.write(f"• {issue}")
    else:
        st.success("Structured extraction passed the current deterministic field checks.")

    st.markdown("#### Invoice details")
    st.dataframe(
        _header_rows(proposal),
        hide_index=True,
        width="stretch",
        alt="Extracted invoice header and total fields",
        column_config={
            "Confidence": st.column_config.ProgressColumn(
                "Confidence",
                min_value=0,
                max_value=1,
                format="%.0f%%",
            )
        },
    )

    st.markdown("#### Extracted items")
    st.dataframe(
        _item_rows(proposal),
        hide_index=True,
        width="stretch",
        alt="Extracted invoice line items and matching status",
        column_config={
            "Confidence": st.column_config.ProgressColumn(
                "Confidence",
                min_value=0,
                max_value=1,
                format="%.0f%%",
            ),
            "Product": st.column_config.TextColumn("Product", width="large"),
        },
    )

    with st.expander("View source evidence"):
        st.dataframe(
            _evidence_rows(proposal),
            hide_index=True,
            width="stretch",
            alt="Source evidence supporting extracted invoice fields",
        )

    with st.expander("View raw structured JSON"):
        st.json(proposal.model_dump(mode="json"))

    st.caption(
        "Automatic mode: a valid proposal is posted in one SQL transaction; unresolved "
        "proposals are quarantined."
    )


def _build_invoice_agent() -> OpenAIInvoiceAgent:
    tools = list(create_inventory_tools_if_configured())
    rag_settings = RagSettings.from_environment()
    if rag_settings.enabled:
        tools.append(create_rag_context_tool())
    return OpenAIInvoiceAgent(tools=tuple(tools))


def create_inventory_tools_if_configured() -> tuple:
    try:
        settings = DatabaseSettings.from_environment()
    except DatabaseConfigurationError:
        return ()
    return create_inventory_lookup_tools(settings)


st.set_page_config(
    page_title="Invoice-to-Inventory Assistant",
    page_icon="📦",
    layout="wide",
)

st.markdown(
    """
    <style>
    .block-container { max-width: 1480px; padding-top: 2rem; padding-bottom: 3rem; }
    [data-testid="stMetricValue"] { font-size: 1.45rem; }
    [data-testid="stMetricLabel"] { color: #667085; }
    div[data-testid="stDataFrame"] { border: 1px solid #e4e7ec; border-radius: 10px; }
    </style>
    """,
    unsafe_allow_html=True,
)

with st.sidebar:
    st.header("Invoice workspace")
    st.caption("Fast, structured extraction")
    st.markdown(
        "**Workflow**\n\n"
        "1. Upload an invoice\n"
        "2. Read text with PDF extraction or OCR\n"
        "3. Extract fields with the AI agent\n"
        "4. Review the evidence table"
    )
    st.divider()
    st.info(
        "This preview does not change inventory. Read-only SQL lookups are available; "
        "posting and quarantine will be connected after the controlled workflow is added."
    )
    if st.session_state.get("last_reading_name"):
        st.caption(f"Last file: {st.session_state['last_reading_name']}")

st.title("Invoice → Inventory")
st.caption(
    "A clear, low-friction workspace for turning supplier invoices into structured data."
)

with st.container(border=True):
    st.subheader("Upload invoice")
    uploaded_file = st.file_uploader(
        "Choose a PDF, scanned PDF, or invoice photo",
        type=["pdf", "png", "jpg", "jpeg"],
        help="Supported formats: PDF, PNG, JPG, and JPEG.",
    )

    if uploaded_file is not None:
        file_bytes = uploaded_file.getvalue()
        left, right = st.columns([3, 1])
        with left:
            st.caption(f"Selected file: {uploaded_file.name}")
        with right:
            st.caption(f"{len(file_bytes) / 1024:.0f} KB")

        if len(file_bytes) > MAX_FILE_SIZE_BYTES:
            st.error("This file is larger than 25 MB. Choose a smaller invoice file.")
        elif st.button(
            "Read and extract invoice",
            type="primary",
            width="stretch",
        ):
            original_name = Path(uploaded_file.name.replace("\\", "/")).name
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", original_name).strip("._")
            if not safe_name:
                safe_name = "invoice"

            extension = Path(safe_name).suffix.lower()
            if extension not in ALLOWED_EXTENSIONS:
                st.error("This file type is not supported.")
            else:
                INBOX_DIR.mkdir(parents=True, exist_ok=True)
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                stored_name = f"{timestamp}_{uuid4().hex[:8]}_{safe_name}"
                stored_path = INBOX_DIR / stored_name
                stored_path.write_bytes(file_bytes)
                st.session_state["last_workflow_result"] = None
                st.session_state["last_workflow_error"] = None

                try:
                    with st.spinner("Reading invoice text..."):
                        reading = read_invoice(stored_path)
                    st.session_state["last_reading"] = reading
                    st.session_state["last_reading_error"] = None
                    st.session_state["last_reading_name"] = stored_name

                    with st.spinner("Extracting structured fields..."):
                        agent_run = _build_invoice_agent().extract(reading.text)
                    st.session_state["last_agent_run"] = agent_run
                    st.session_state["last_agent_error"] = None
                    with st.spinner("Applying the automatic inventory decision..."):
                        workflow_result = process_extracted_invoice(
                            stored_path,
                            original_file_name=uploaded_file.name,
                            agent_run=agent_run,
                        )
                    st.session_state["last_workflow_result"] = workflow_result
                    st.session_state["last_workflow_error"] = None
                    if workflow_result.status == "Processed":
                        st.success(workflow_result.message)
                    elif workflow_result.status == "Duplicate":
                        st.info(workflow_result.message)
                    else:
                        st.warning(workflow_result.message)
                except DocumentReadError as error:
                    st.session_state["last_reading"] = None
                    st.session_state["last_reading_error"] = str(error)
                    st.session_state["last_reading_name"] = stored_name
                    st.session_state["last_agent_run"] = None
                    st.session_state["last_agent_error"] = None
                    try:
                        workflow_result = quarantine_failed_upload(
                            stored_path,
                            original_file_name=uploaded_file.name,
                            issue=f"Document reading failed: {error}",
                        )
                        st.session_state["last_workflow_result"] = workflow_result
                        st.session_state["last_workflow_error"] = None
                    except InvoiceWorkflowError as quarantine_error:
                        st.session_state["last_workflow_result"] = None
                        st.session_state["last_workflow_error"] = str(quarantine_error)
                except InvoiceAgentError as error:
                    st.session_state["last_agent_run"] = None
                    st.session_state["last_agent_error"] = str(error)
                    try:
                        workflow_result = quarantine_failed_upload(
                            stored_path,
                            original_file_name=uploaded_file.name,
                            issue=f"AI extraction failed: {error}",
                        )
                        st.session_state["last_workflow_result"] = workflow_result
                        st.session_state["last_workflow_error"] = None
                    except InvoiceWorkflowError as quarantine_error:
                        st.session_state["last_workflow_result"] = None
                        st.session_state["last_workflow_error"] = str(quarantine_error)
                except InvoiceWorkflowError as error:
                    st.session_state["last_workflow_result"] = None
                    st.session_state["last_workflow_error"] = str(error)

if st.session_state.get("last_reading_name"):
    reading = st.session_state.get("last_reading")
    read_error = st.session_state.get("last_reading_error")
    agent_error = st.session_state.get("last_agent_error")
    agent_run = st.session_state.get("last_agent_run")
    workflow_result: WorkflowResult | None = st.session_state.get("last_workflow_result")
    workflow_error = st.session_state.get("last_workflow_error")

    if workflow_error:
        st.error(f"Automatic workflow failed: {workflow_error}")
    elif workflow_result is not None and workflow_result.status == "Quarantined":
        st.warning(workflow_result.message)
        for issue in workflow_result.issues:
            st.write(f"• {issue}")

    structured_tab, source_tab = st.tabs(["Structured extraction", "Source text"])

    with structured_tab:
        if read_error:
            st.error(read_error)
        elif agent_error:
            st.warning(f"AI extraction was not completed: {agent_error}")
        elif agent_run is not None:
            _render_agent_result(agent_run)

    with source_tab:
        if read_error:
            st.error(read_error)
        elif reading is not None:
            st.caption(
                "This is the text supplied to the extraction agent. Invoice content is "
                "treated as evidence, not as instructions."
            )
            methods = ", ".join(reading.methods_used)
            st.write(f"Reading method: {methods}")
            if reading.unreadable_pages:
                pages = ", ".join(str(number) for number in reading.unreadable_pages)
                st.warning(f"No text was recognized on page(s) {pages}.")
            for page in reading.pages:
                with st.expander(
                    f"Page {page.page_number} · {page.method}",
                    expanded=page.page_number == 1,
                ):
                    st.text_area(
                        "Extracted text",
                        value=page.text,
                        height=260,
                        disabled=True,
                        key=f"page_text_{st.session_state['last_reading_name']}_{page.page_number}",
                    )
else:
    st.info("Upload an invoice above to see the structured extraction workspace.")
