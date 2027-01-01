"""Optional read-only client for the Public-RAG HTTP API."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from dotenv import load_dotenv

from invoice_app.invoice_agent import AgentTool
from invoice_app.resource_limits import MAX_RAG_QUESTION_CHARS, MAX_RAG_RESPONSE_BYTES, MAX_TOOL_OUTPUT_CHARS


class RagClientError(RuntimeError):
    """The local RAG service could not answer a read-only context request."""


@dataclass(frozen=True)
class RagSettings:
    enabled: bool
    base_url: str
    timeout_seconds: int

    @classmethod
    def from_environment(cls) -> "RagSettings":
        load_dotenv()
        enabled = os.getenv("RAG_ENABLED", "false").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        base_url = os.getenv("RAG_BASE_URL", "http://localhost:8000").strip().rstrip("/")
        timeout_value = os.getenv("RAG_TIMEOUT_SECONDS", "3").strip()
        try:
            timeout_seconds = int(timeout_value)
        except ValueError as error:
            raise RagClientError("RAG_TIMEOUT_SECONDS must be a positive integer.") from error
        if not base_url:
            raise RagClientError("RAG_BASE_URL cannot be empty.")
        if timeout_seconds < 1:
            raise RagClientError("RAG_TIMEOUT_SECONDS must be a positive integer.")
        return cls(
            enabled=enabled,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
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
        if not question.strip():
            raise RagClientError("RAG questions cannot be empty.")
        if len(question) > MAX_RAG_QUESTION_CHARS:
            raise RagClientError("RAG question exceeds the request limit.")

        request = Request(
            f"{self.settings.base_url}/api/ask",
            data=json.dumps({"question": question}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.settings.timeout_seconds) as response:
                body = response.read(MAX_RAG_RESPONSE_BYTES + 1)
                if len(body) > MAX_RAG_RESPONSE_BYTES:
                    raise RagClientError("RAG response exceeds the byte limit.")
                payload = json.loads(body.decode("utf-8"))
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
        if not isinstance(payload.get("answer", ""), str) or any(
            not isinstance(payload.get(key, []), list) or len(payload.get(key, [])) > 20
            for key in ("sources", "evidence")
        ):
            raise RagClientError("RAG response fields are invalid or exceed the item limit.")

        return RagAnswer(
            answer=str(payload.get("answer", "")),
            sources=list(payload.get("sources") or []),
            evidence=list(payload.get("evidence") or []),
            search_mode=payload.get("search_mode"),
        )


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
