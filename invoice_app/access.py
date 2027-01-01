"""Local OS-user boundary. Shared access stays closed until trusted identity exists."""

import getpass
import os

from dotenv import load_dotenv


class AccessDenied(RuntimeError):
    """An action is unavailable under the current deployment policy."""


def require_permission(permission: str) -> str:
    """Resolve permission on the server for every action; never accept UI claims."""
    load_dotenv()
    if os.getenv("APP_DEPLOYMENT", "local").strip().lower() != "local":
        raise AccessDenied("External sharing is disabled: trusted authentication and authorization are not configured.")
    # Inspect effective Streamlit configuration, including CLI/environment overrides.
    # Loopback binding is the boundary, not client IPs or spoofable proxy headers.
    import streamlit as st
    if st.get_option("server.address") not in {"127.0.0.1", "::1", "localhost"}:
        raise AccessDenied("Local operation requires Streamlit server.address to be loopback. External sharing is disabled.")
    permissions = {value.strip() for value in os.getenv(
        "APP_LOCAL_PERMISSIONS", "read,review,post"
    ).split(",")}
    if permission not in {"read", "review", "post"} or permission not in permissions:
        raise AccessDenied(f"Permission required: {permission}.")
    return f"local:{getpass.getuser()}"[:200]

