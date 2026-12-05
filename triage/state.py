"""Shared state for one incident investigation.

Nodes return *full replacement values* for the keys they change (no reducers),
so the same node functions work in LangGraph and in the built-in mini runner.
"""
from __future__ import annotations

import time
import uuid
from typing import TypedDict


class IncidentState(TypedDict, total=False):
    incident_id: str
    alert: dict
    severity: str
    status: str  # investigating | awaiting_approval | resolved_dry_run | rejected | escalated | no_action
    plan: list  # tool calls waiting to run
    evidence: list  # executed tool calls with outputs
    steps: int  # tool calls executed so far
    max_steps: int
    rounds: int  # planning rounds so far
    runbooks: list
    diagnosis: dict
    proposed_fix: dict
    approval: dict
    execution: dict
    report: str
    trace: list


def new_state(alert: dict, max_steps: int = 10) -> IncidentState:
    return IncidentState(
        incident_id="INC-" + uuid.uuid4().hex[:8].upper(),
        alert=alert,
        severity="",
        status="investigating",
        plan=[],
        evidence=[],
        steps=0,
        max_steps=max_steps,
        rounds=0,
        runbooks=[],
        diagnosis={},
        proposed_fix={},
        approval={"status": "not_requested"},
        execution={"status": "not_executed"},
        report="",
        trace=[],
    )


def add_trace(state: dict, node: str, message: str) -> list:
    """Return a new trace list with one more event appended."""
    return list(state.get("trace", [])) + [
        {"t": round(time.time(), 3), "node": node, "message": message}
    ]
