"""Local OS-user boundary. Shared access stays closed until trusted identity exists."""

import getpass
import os
from contextlib import contextmanager
from contextvars import ContextVar

from dotenv import load_dotenv

_nicegui_request = ContextVar("nicegui_request", default=False)


@contextmanager
def nicegui_access():
    """Mark trusted UI work; check the actual listener again on every action."""
    token = _nicegui_request.set(True)
    try:
        yield
    finally:
        _nicegui_request.reset(token)


class AccessDenied(RuntimeError):
    """An action is unavailable under the current deployment policy."""


def require_permission(permission: str) -> str:
    """Resolve permission on the server for every action; never accept UI claims."""
    load_dotenv()
    if os.getenv("APP_DEPLOYMENT", "local").strip().lower() != "local":
        raise AccessDenied("External sharing is disabled: trusted authentication and authorization are not configured.")
    # Loopback binding is the boundary, not client IPs or proxy headers.
    if _nicegui_request.get():
        from nicegui.server import Server
        server = getattr(Server, "instance", None)
        if server is None or server.config.host not in {"127.0.0.1", "::1", "localhost"} \
                or server.config.uds or server.config.fd is not None:
            raise AccessDenied("Local operation requires a loopback listener. External sharing is disabled.")
    else:
        import streamlit as st
        if st.get_option("server.address") not in {"127.0.0.1", "::1", "localhost"}:
            raise AccessDenied("Local operation requires Streamlit server.address to be loopback. External sharing is disabled.")
    permissions = {value.strip() for value in os.getenv(
        "APP_LOCAL_PERMISSIONS", "read,review,post"
    ).split(",")}
    if permission not in {"read", "review", "post"} or permission not in permissions:
        raise AccessDenied(f"Permission required: {permission}.")
    return f"local:{getpass.getuser()}"[:200]

