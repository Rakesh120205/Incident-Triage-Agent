"""The workflow's node functions. Each takes the state and returns the keys it changes."""
from __future__ import annotations

import re
import time

from . import heuristics
from .fixes import propose_fix
from .knowledge import RunbookRetriever
from .report import build_report
from .state import add_trace
from .tools import ToolRunner, call_key

MAX_ROUNDS = 5


def classify_severity(alert: dict) -> str:
    given = str(alert.get("severity", "")).upper()
    if given in ("P1", "P2", "P3", "P4"):
        return given
    text = heuristics.alert_text(alert).lower()
    if re.search(r"no customer|small number of", text):
        return "P3"
    if re.search(
        r"outage|\bdown\b|unavailable|5xx|\b5\d\d\b|\b5\d\ds\b|error rate|fail(?:s|ed|ing|ures?)?\b|cannot|can't|"
        r"crash|handshake|expired|no space|write errors|returning errors",
        text,
    ):
        return "P1"
    if re.search(r"latency|slow|time[sd]?[ -]?out|timing out|hang|throughput|degrad|high (cpu|memory)|restart|replaced|cpu at", text):
        return "P2"
    return "P3"


def execute_dry_run(state: dict) -> dict:
    fix = state.get("proposed_fix", {})
    detail = f"DRY RUN - would run: {fix.get('command') or fix.get('action')}  (nothing was executed)"
    return {
        "execution": {"status": "dry_run", "detail": detail},
        "status": "resolved_dry_run",
        "trace": add_trace(state, "execute", detail),
    }


def make_nodes(llm, env, approval_fn, retriever: RunbookRetriever | None = None):
    tools = ToolRunner(env)
    retriever = retriever or RunbookRetriever()

    def ingest(state):
        alert = dict(state["alert"])
        if not alert.get("title"):
            raise ValueError("alert needs a title")
        alert.setdefault("service", "unknown")
        alert.setdefault("description", "")
        alert.setdefault("timestamp", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        return {"alert": alert, "trace": add_trace(state, "ingest", f"received alert '{alert['title']}' for {alert['service']}")}

    def triage(state):
        sev = classify_severity(state["alert"])
        return {"severity": sev, "trace": add_trace(state, "triage", f"severity {sev}")}

    def plan(state):
        calls = llm.plan(state)
        allowed = getattr(env, "allowed_tools", None)
        if allowed is not None:  # e.g. pasted text: do not plan checks that cannot exist
            calls = [c for c in calls if c.get("tool") in allowed]
        done = {ev["key"] for ev in state.get("evidence", [])}
        remaining = state["max_steps"] - state["steps"]
        fresh = [c for c in calls if call_key(c) not in done][: max(0, remaining)]
        names = ", ".join(f"{c['tool']}({', '.join(str(v) for v in c['args'].values())[:40]})" for c in fresh) or "nothing new"
        return {
            "plan": fresh,
            "rounds": state["rounds"] + 1,
            "trace": add_trace(state, "plan", f"round {state['rounds'] + 1}: {names}"),
        }

    def investigate(state):
        evidence = list(state["evidence"])
        trace = state.get("trace", [])
        for call in state["plan"]:
            output, is_error = tools.run(call)
            eid = f"E{len(evidence) + 1}"
            evidence.append({"id": eid, "call": call, "key": call_key(call), "output": output, "error": is_error})
            tag = "error" if is_error else "ok"
            trace = trace + [{"t": round(time.time(), 3), "node": "investigate", "message": f"{eid} {call['tool']} -> {tag}"}]
        return {"evidence": evidence, "steps": state["steps"] + len(state["plan"]), "plan": [], "trace": trace}

    def retrieve_runbooks(state):
        alert = state["alert"]
        query = alert["title"] + " " + alert.get("description", "") + " "
        query += " ".join(ev["output"][:400] for ev in state["evidence"] if not ev["error"])
        found = retriever.search(query, k=2)
        return {"runbooks": found, "trace": add_trace(state, "retrieve_runbooks", f"{len(found)} runbook(s) matched")}

    def diagnose(state):
        diagnosis = llm.diagnose(state)
        msg = f"{diagnosis['category']} (confidence {diagnosis['confidence']})"
        return {"diagnosis": diagnosis, "trace": add_trace(state, "diagnose", msg)}

    def propose(state):
        fix = propose_fix(state["diagnosis"], state["alert"], heuristics.ESCALATE_BELOW)
        update = {"proposed_fix": fix, "trace": add_trace(state, "propose_fix", f"{fix['action']} (risk {fix['risk']})")}
        if fix["action"] == "escalate_to_oncall":
            update["status"] = "escalated"
        return update

    def approval_gate(state):
        fix = state["proposed_fix"]
        if not fix.get("requires_approval"):
            return {"approval": {"status": "not_required"}, "trace": add_trace(state, "approval_gate", "no approval needed")}
        decision = approval_fn(state)
        if decision not in ("approved", "rejected", "pending"):
            decision = "rejected"
        update = {
            "approval": {"status": decision, "by": "policy", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
            "trace": add_trace(state, "approval_gate", f"decision: {decision}"),
        }
        update["status"] = {"approved": "approved", "rejected": "rejected", "pending": "awaiting_approval"}[decision]
        return update

    def execute(state):
        return execute_dry_run(state)

    def report(state):
        return {"report": build_report(state)}

    return {
        "ingest": ingest,
        "triage": triage,
        "plan": plan,
        "investigate": investigate,
        "retrieve_runbooks": retrieve_runbooks,
        "diagnose": diagnose,
        "propose_fix": propose,
        "approval_gate": approval_gate,
        "execute": execute,
        "report": report,
    }


# ---- routers (pure functions of the state) ------------------------------------------

def route_after_plan(state) -> str:
    return "investigate" if state.get("plan") else "propose_fix"


def route_after_diagnose(state) -> str:
    wants_more = state["diagnosis"].get("needs_more_evidence", False)
    if wants_more and state["steps"] < state["max_steps"] and state["rounds"] < MAX_ROUNDS:
        return "plan"
    return "propose_fix"


def route_after_approval(state) -> str:
    return "execute" if state.get("approval", {}).get("status") == "approved" else "report"


def resume_after_decision(state: dict, decision: str, approver: str = "human") -> dict:
    """Finish an incident that was waiting for a human (API flow)."""
    if state.get("status") != "awaiting_approval":
        raise ValueError(f"incident is not awaiting approval (status: {state.get('status')})")
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be 'approved' or 'rejected'")
    state = dict(state)
    state["approval"] = {"status": decision, "by": approver, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    state["trace"] = add_trace(state, "approval_gate", f"{decision} by {approver}")
    if decision == "approved":
        state.update(execute_dry_run(state))
    else:
        state["status"] = "rejected"
    state["report"] = build_report(state)
    return state
