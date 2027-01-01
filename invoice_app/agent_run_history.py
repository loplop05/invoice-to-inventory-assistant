"""Persistence for agent proposals, tools, validation, and final outcomes."""

from __future__ import annotations

import json
import os
from typing import Any

from invoice_app.invoice_agent import AgentRun


class AgentRunHistoryError(RuntimeError):
    """A failure while saving evaluation history."""


def record_agent_run(
    agent_run: AgentRun | None,
    *,
    invoice_id: int | None,
    final_status: str,
    error_text: str | None = None,
    cursor,
    model_name: str | None = None,
    tool_summary: list | None = None,
) -> int:
    """Insert terminal history using the draft reconciler's transaction."""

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
        tool_calls = [{"name": call.name[:100], "cached": call.cached,
                       "failed": bool(call.error), "started_at": call.started_at,
                       "completed_at": call.completed_at} for call in agent_run.tool_calls[:16]]
        validation_issues = list(agent_run.validation_issues)

    # A draft reconciler supplies a cursor and saves its AgentRunId in this same
    # transaction. A lost acknowledgement cannot produce another history record.
    try:
        cursor.execute(
            "INSERT INTO dbo.AgentRuns "
            "(InvoiceId, ModelName, ResponseId, ProposalJson, ToolCallsJson, "
            "ValidationIssuesJson, FinalStatus, ErrorText) "
            "OUTPUT INSERTED.AgentRunId "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            invoice_id,
            model_name if model_name is not None else os.getenv("OPENAI_MODEL", "").strip() or None,
            response_id,
            proposal_json,
            json.dumps(tool_summary if tool_summary is not None else tool_calls, ensure_ascii=False, default=str),
            json.dumps(validation_issues, ensure_ascii=False),
            final_status,
            (error_text or "")[:2000] or None,
        )
        run_id = int(cursor.fetchone()[0])
        return run_id
    except Exception as error:
        raise AgentRunHistoryError("Agent run history could not be saved.") from error
