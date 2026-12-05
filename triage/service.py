"""Framework-independent service layer used by the HTTP API (and testable without FastAPI)."""
from __future__ import annotations

import threading

from .environment import LocalEnvironment, SimulatedEnvironment
from .nodes import resume_after_decision
from .runner import load_scenario, run_alert


class NotFound(KeyError):
    pass


class IncidentService:
    """Holds incidents in memory. Swap `_incidents` for a database to persist them."""

    def __init__(self, llm=None):
        self.llm = llm
        self._incidents: dict[str, dict] = {}
        self._lock = threading.Lock()

    def submit(self, alert: dict, scenario: str | None = None, env=None) -> dict:
        """Investigate an alert. State-changing fixes are parked as 'awaiting_approval'."""
        if env is None:
            env = SimulatedEnvironment(load_scenario(scenario).get("environment", {})) if scenario else LocalEnvironment()
        state = run_alert(alert, env, llm=self.llm, approval="pending")
        advise = getattr(self.llm, "advise", None)
        if advise and state.get("diagnosis", {}).get("category") != "unknown":
            advisory = advise(state)
            if advisory:
                state["advisory"] = advisory
        with self._lock:
            self._incidents[state["incident_id"]] = state
        return state

    def get(self, incident_id: str) -> dict:
        with self._lock:
            if incident_id not in self._incidents:
                raise NotFound(incident_id)
            return self._incidents[incident_id]

    def list(self) -> list:
        with self._lock:
            return [
                {
                    "incident_id": s["incident_id"],
                    "title": s["alert"]["title"],
                    "severity": s["severity"],
                    "status": s["status"],
                    "category": s["diagnosis"].get("category"),
                }
                for s in self._incidents.values()
            ]

    def decide(self, incident_id: str, decision: str, approver: str = "human") -> dict:
        with self._lock:
            if incident_id not in self._incidents:
                raise NotFound(incident_id)
            updated = resume_after_decision(self._incidents[incident_id], decision, approver)
            self._incidents[incident_id] = updated
            return updated


def summarize(state: dict) -> dict:
    """Compact JSON view of an incident for API responses."""
    return {
        "incident_id": state["incident_id"],
        "status": state["status"],
        "severity": state["severity"],
        "diagnosis": state["diagnosis"],
        "proposed_fix": state["proposed_fix"],
        "approval": state["approval"],
        "execution": state["execution"],
        "evidence_count": len(state["evidence"]),
    }
