from datetime import datetime
from pathlib import Path
import re
from uuid import uuid4

import streamlit as st

from document_reader import DocumentReadError, read_invoice


PROJECT_DIR = Path(__file__).resolve().parent
INBOX_DIR = PROJECT_DIR / "data" / "inbox"
MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}


st.set_page_config(
    page_title="Invoice-to-Inventory Assistant",
    page_icon="📦",
    layout="centered",
)
st.set_page_title("Invoice-to-Inventory Assistant")

st.title("Invoice-to-Inventory Assistant")
st.write(
    "Upload an English supplier invoice. The app saves it and displays the text "
    "it can read. Product matching and inventory updates come in later steps."
)

st.subheader("Upload an invoice")
uploaded_file = st.file_uploader(
    "Choose a PDF, scanned PDF, or photo",
    type=["pdf", "png", "jpg", "jpeg"],
    help="Supported formats: PDF, PNG, JPG, and JPEG.",
)

if uploaded_file is not None:
    file_bytes = uploaded_file.getvalue()

    if len(file_bytes) > MAX_FILE_SIZE_BYTES:
        st.error("This file is larger than 25 MB. Choose a smaller invoice file.")
    else:
        st.caption(f"Selected file: {uploaded_file.name}")

        if st.button("Save and read invoice", type="primary"):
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

                st.success("Invoice saved.")
                st.write(f"Saved file: {stored_name}")

                try:
                    with st.spinner("Reading invoice text..."):
                        reading = read_invoice(stored_path)
                    st.session_state["last_reading"] = reading
                    st.session_state["last_reading_error"] = None
                    st.session_state["last_reading_name"] = stored_name
                except DocumentReadError as error:
                    st.session_state["last_reading"] = None
                    st.session_state["last_reading_error"] = str(error)
                    st.session_state["last_reading_name"] = stored_name

if st.session_state.get("last_reading_name"):
    st.subheader("Invoice reading result")
    st.caption(
        "This step shows raw text only. It does not interpret product fields "
        "or update inventory yet."
    )

    read_error = st.session_state.get("last_reading_error")
    if read_error:
        st.error(read_error)
    else:
        reading = st.session_state.get("last_reading")
        if reading is not None:
            methods = ", ".join(reading.methods_used)
            st.write(f"Reading method: {methods}")

            if reading.unreadable_pages:
                pages = ", ".join(str(number) for number in reading.unreadable_pages)
                st.warning(
                    f"No text was recognized on page(s) {pages}. This prototype "
                    "keeps the file in the inbox. Automatic retries, quarantine, "
                    "and issue logging will be added in a later step."
                )

            for page in reading.pages:
                with st.expander(
                    f"Page {page.page_number} - {page.method}",
                    expanded=page.page_number == 1,
                ):
                    st.text_area(
                        "Extracted text",
                        value=page.text,
                        height=260,
                        disabled=True,
                        key=f"page_text_{st.session_state['last_reading_name']}_{page.page_number}",
                    )
                
