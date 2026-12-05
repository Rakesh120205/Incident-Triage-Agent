"""Markdown incident report."""
from __future__ import annotations

import time


def build_report(state: dict) -> str:
    alert = state["alert"]
    diag = state.get("diagnosis", {})
    fix = state.get("proposed_fix", {})
    approval = state.get("approval", {})
    execution = state.get("execution", {})

    lines = [
        f"# Incident {state['incident_id']}: {alert.get('title', '(untitled)')}",
        "",
        f"- **Service:** {alert.get('service', 'unknown')}",
        f"- **Severity:** {state.get('severity', '?')}",
        f"- **Status:** {state.get('status', '?')}",
        f"- **Generated:** {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
        "",
        "## Root cause",
        f"{diag.get('root_cause', 'n/a')}",
        "",
        f"- **Category:** `{diag.get('category', 'n/a')}`",
        f"- **Confidence:** {diag.get('confidence', 'n/a')}",
        f"- **Why:** {diag.get('rationale', 'n/a')}",
        "",
        "## Evidence",
        "| ID | Tool | Arguments | Result |",
        "|---|---|---|---|",
    ]
    for ev in state.get("evidence", []):
        first = ev["output"].strip().splitlines()[:1]
        gist = (first[0] if first else "(empty)")[:70].replace("|", "/")
        flag = " (error)" if ev.get("error") else ""
        args = ", ".join(f"{k}={str(v)[:40]}" for k, v in ev["call"]["args"].items()).replace("|", "/")
        lines.append(f"| {ev['id']} | {ev['call']['tool']} | {args} | {gist}{flag} |")

    lines += ["", "## Runbooks consulted"]
    for rb in state.get("runbooks", []) or []:
        lines.append(f"- {rb['title']} (relevance {rb['score']})")
    if not state.get("runbooks"):
        lines.append("- none matched")

    lines += [
        "",
        "## Recommended action",
        f"- **Action:** `{fix.get('action', 'n/a')}` (risk: {fix.get('risk', 'n/a')})",
        f"- **What:** {fix.get('summary', 'n/a')}",
    ]
    if fix.get("command"):
        lines.append(f"- **Command (NOT executed automatically):** `{fix['command']}`")
    if fix.get("follow_up"):
        lines.append(f"- **Follow-up:** {fix['follow_up']}")

    lines += [
        "",
        "## Approval and execution",
        f"- **Approval:** {approval.get('status', 'n/a')}"
        + (f" by {approval['by']}" if approval.get("by") else ""),
        f"- **Execution:** {execution.get('status', 'n/a')}"
        + (f" - {execution['detail']}" if execution.get("detail") else ""),
        "",
        "## Investigation timeline",
    ]
    for event in state.get("trace", []):
        lines.append(f"- `{event['node']}`: {event['message']}")
    return "\n".join(lines) + "\n"
