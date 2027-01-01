"""Optional read-only client for the Public-RAG HTTP API."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from dotenv import load_dotenv

from invoice_app.invoice_agent import AgentTool
from invoice_app.resource_limits import MAX_RAG_QUESTION_CHARS, MAX_RAG_RESPONSE_BYTES, MAX_TOOL_OUTPUT_CHARS


class RagClientError(RuntimeError):
    """The local RAG service could not answer a read-only context request."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Do not forward context or configured credentials to another endpoint.
        return None


urlopen = build_opener(_NoRedirect).open


@dataclass(frozen=True)
class RagSettings:
    enabled: bool
    base_url: str
    timeout_seconds: int
    api_key: str | None = field(default=None, repr=False)
    bearer_token: str | None = field(default=None, repr=False)

    def __post_init__(self):
        try:
            url = urlsplit(self.base_url)
            url.port
        except ValueError:
            raise RagClientError("RAG_BASE_URL is invalid.") from None
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username
                or url.password or url.query or url.fragment):
            raise RagClientError("RAG_BASE_URL must be an HTTP(S) service URL without credentials, query or fragment.")
        if url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise RagClientError("Non-loopback RAG requires HTTPS.")
        if type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 30:
            raise RagClientError("RAG_TIMEOUT_SECONDS must be an integer from 1 to 30.")
        if self.api_key and self.bearer_token:
            raise RagClientError("Configure only one RAG authentication method.")
        if any(value and ("\r" in value or "\n" in value) for value in (self.api_key, self.bearer_token)):
            raise RagClientError("RAG credentials cannot contain line breaks.")

    @classmethod
    def from_environment(cls) -> "RagSettings":
        load_dotenv()
        enabled_value = os.getenv("RAG_ENABLED", "false").strip().lower()
        if enabled_value not in {"1", "true", "yes", "0", "false", "no"}:
            raise RagClientError("RAG_ENABLED must be true or false.")
        enabled = enabled_value in {"1", "true", "yes"}
        base_url = os.getenv("RAG_BASE_URL", "http://localhost:8000").strip().rstrip("/")
        timeout_value = os.getenv("RAG_TIMEOUT_SECONDS", "3").strip()
        try:
            timeout_seconds = int(timeout_value)
        except ValueError as error:
            raise RagClientError("RAG_TIMEOUT_SECONDS must be a positive integer.") from error
        return cls(
            enabled=enabled,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            api_key=os.getenv("RAG_API_KEY", "").strip() or None,
            bearer_token=os.getenv("RAG_BEARER_TOKEN", "").strip() or None,
        )


@dataclass(frozen=True)
class RagAnswer:
    answer: str
    sources: list[Any]
    evidence: list[Any]
    search_mode: str | None

    def as_tool_result(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "sources": self.sources,
            "evidence": self.evidence,
            "search_mode": self.search_mode,
        }


class RagClient:
    """Call only the RAG project's read-only /api/ask endpoint."""

    def __init__(self, settings: RagSettings | None = None) -> None:
        self.settings = settings or RagSettings.from_environment()

    def ask(self, question: str) -> RagAnswer:
        if not self.settings.enabled:
            raise RagClientError("The optional context service is disabled.")
        if not isinstance(question, str) or not question.strip():
            raise RagClientError("RAG questions cannot be empty.")
        if len(question) > MAX_RAG_QUESTION_CHARS:
            raise RagClientError("RAG question exceeds the request limit.")

        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.settings.api_key:
            headers["X-API-Key"] = self.settings.api_key
        if self.settings.bearer_token:
            headers["Authorization"] = f"Bearer {self.settings.bearer_token}"
        request = Request(
            f"{self.settings.base_url}/api/ask",
            data=json.dumps({"question": question}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.settings.timeout_seconds) as response:
                body = response.read(MAX_RAG_RESPONSE_BYTES + 1)
                if len(body) > MAX_RAG_RESPONSE_BYTES:
                    raise RagClientError("RAG response exceeds the byte limit.")
                payload = json.loads(body.decode("utf-8"), parse_constant=_invalid_constant)
        except HTTPError as error:
            raise RagClientError(f"RAG service returned HTTP {error.code}.") from error
        except (URLError, TimeoutError) as error:
            raise RagClientError(
                "RAG service is unavailable. Continue with invoice evidence; supplier context is advisory."
            ) from error
        except (ValueError, UnicodeError, RecursionError) as error:
            raise RagClientError("RAG service returned invalid JSON.") from error

        if not isinstance(payload, dict):
            raise RagClientError("RAG service returned an invalid response object.")
        if payload.get("error"):
            raise RagClientError("RAG service reported an error.")
        if len(json.dumps(payload, ensure_ascii=False)) > MAX_TOOL_OUTPUT_CHARS:
            raise RagClientError("RAG context exceeds the tool-output limit.")
        if not isinstance(payload.get("answer"), str) or not payload["answer"].strip() or any(
            not isinstance(payload.get(key, []), list) or len(payload.get(key, [])) > 20
            or any(not isinstance(item, (str, dict)) for item in payload.get(key, []))
            for key in ("sources", "evidence")
        ) or (payload.get("search_mode") is not None and (
            not isinstance(payload["search_mode"], str) or len(payload["search_mode"]) > 100
        )):
            raise RagClientError("RAG response fields are invalid or exceed the item limit.")

        return RagAnswer(
            answer=payload["answer"],
            sources=list(payload.get("sources") or []),
            evidence=list(payload.get("evidence") or []),
            search_mode=payload.get("search_mode"),
        )


def _invalid_constant(value):
    raise ValueError("Non-finite JSON number.")


def create_rag_context_tool(client: RagClient | None = None) -> AgentTool:
    """Create a bounded agent tool for read-only supplier context."""

    active_client = client or RagClient()

    def retrieve(arguments: dict[str, Any]) -> dict[str, Any]:
        if set(arguments) != {"question"} or not isinstance(arguments["question"], str):
            raise ValueError("Supplier context requires only a text question.")
        if not arguments["question"].strip():
            raise ValueError("Supplier context requires a nonempty question.")
        return active_client.ask(arguments["question"].strip()).as_tool_result()

    return AgentTool(
        name="retrieve_supplier_context",
        description=(
            "Read supplier and product context from the local RAG service. "
            "This tool is advisory only; it cannot change inventory."
        ),
        parameters={
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "A focused question about supplier or product context.",
                }
            },
            "required": ["question"],
            "additionalProperties": False,
        },
        handler=retrieve,
    )
