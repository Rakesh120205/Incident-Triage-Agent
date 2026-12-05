"""Approval policies. Each takes the incident state and returns a decision string:
'approved', 'rejected' or 'pending' (a human decides later via the API)."""
from __future__ import annotations


def auto_reject(state: dict) -> str:
    """Safe default for evaluation and demos: never approves anything."""
    return "rejected"


def auto_approve(state: dict) -> str:
    """For tests only. Even when approved, execution is a dry run."""
    return "approved"


def always_pending(state: dict) -> str:
    """API mode: park the incident until a human calls approve/reject."""
    return "pending"


def interactive(state: dict) -> str:
    fix = state["proposed_fix"]
    print("\n--- APPROVAL REQUIRED ---")
    print(f"Incident : {state['incident_id']}  ({state['severity']})")
    print(f"Diagnosis: {state['diagnosis']['root_cause']}  (confidence {state['diagnosis']['confidence']})")
    print(f"Proposed : {fix['action']} (risk: {fix['risk']})")
    print(f"           {fix['summary']}")
    if fix.get("command"):
        print(f"Command  : {fix['command']}")
    print("(Nothing runs for real: approval triggers a dry run only.)")
    answer = input("Approve this action? [y/N] ").strip().lower()
    return "approved" if answer in ("y", "yes") else "rejected"


POLICIES = {
    "auto-reject": auto_reject,
    "auto-approve": auto_approve,
    "pending": always_pending,
    "interactive": interactive,
}
