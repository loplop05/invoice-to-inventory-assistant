"""Persistence for agent proposals, tools, validation, and final outcomes."""

from __future__ import annotations

from dataclasses import asdict
import json
import os
from typing import Any

from invoice_app.database import DatabaseSettings, connect
from invoice_app.invoice_agent import AgentRun


class AgentRunHistoryError(RuntimeError):
    """A failure while saving evaluation history."""


def record_agent_run(
    agent_run: AgentRun | None,
    *,
    invoice_id: int | None,
    final_status: str,
    error_text: str | None = None,
    settings: DatabaseSettings | None = None,
) -> int:
    """Save one terminal run record without changing inventory tables."""

    allowed_statuses = {"Processed", "Duplicate", "Quarantined", "Failed"}
    if final_status not in allowed_statuses:
        raise AgentRunHistoryError(f"Unsupported agent run status: {final_status}")

    proposal_json = None
    response_id = None
    tool_calls: list[dict[str, Any]] = []
    validation_issues: list[str] = []
    if agent_run is not None:
        proposal_json = json.dumps(
            (agent_run.raw_proposal or agent_run.proposal).model_dump(mode="json"),
            ensure_ascii=False,
        )
        response_id = agent_run.response_id
        tool_calls = [asdict(tool_call) for tool_call in agent_run.tool_calls]
        validation_issues = list(agent_run.validation_issues)

    connection = connect(settings)
    try:
        cursor = connection.cursor()
        cursor.execute(
            "INSERT INTO dbo.AgentRuns "
            "(InvoiceId, ModelName, ResponseId, ProposalJson, ToolCallsJson, "
            "ValidationIssuesJson, FinalStatus, ErrorText) "
            "OUTPUT INSERTED.AgentRunId "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            invoice_id,
            os.getenv("OPENAI_MODEL", "").strip() or None,
            response_id,
            proposal_json,
            json.dumps(tool_calls, ensure_ascii=False, default=str),
            json.dumps(validation_issues, ensure_ascii=False),
            final_status,
            (error_text or "")[:2000] or None,
        )
        run_id = int(cursor.fetchone()[0])
        connection.commit()
        return run_id
    except Exception as error:
        connection.rollback()
        raise AgentRunHistoryError("Agent run history could not be saved.") from error
    finally:
        connection.close()
