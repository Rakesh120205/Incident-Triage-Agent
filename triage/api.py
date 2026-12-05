"""FastAPI app.   Run:  uvicorn triage.api:app --reload

    POST /alerts                       submit an alert (optionally {"scenario": "s01_oom"} for a simulated env)
    GET  /incidents                    list incidents
    GET  /incidents/{id}               full incident (evidence, diagnosis, trace)
    GET  /incidents/{id}/report        markdown report
    POST /incidents/{id}/approve       human approves the proposed fix (dry run only)
    POST /incidents/{id}/reject        human rejects it
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .llm import make_llm
from .service import IncidentService, NotFound, summarize

app = FastAPI(title="AI Incident Triage Agent", version="0.1.0")
service = IncidentService(llm=make_llm())


class AlertIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    service: str = Field(default="unknown", pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    description: str = Field(default="", max_length=2000)
    severity: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)


class SubmitIn(BaseModel):
    alert: AlertIn
    scenario: str | None = Field(default=None, description="optional built-in scenario id for a simulated environment")


class DecisionIn(BaseModel):
    approver: str = Field(default="human", max_length=100)


@app.get("/health")
def health():
    return {"status": "ok", "llm": service.llm.name if service.llm else "default"}


@app.post("/alerts")
def submit_alert(body: SubmitIn):
    try:
        state = service.submit(body.alert.model_dump(exclude_none=True), body.scenario)
    except FileNotFoundError:
        raise HTTPException(404, f"unknown scenario: {body.scenario}")
    return summarize(state)


@app.get("/incidents")
def list_incidents():
    return service.list()


@app.get("/incidents/{incident_id}")
def get_incident(incident_id: str):
    try:
        return service.get(incident_id)
    except NotFound:
        raise HTTPException(404, "incident not found")


@app.get("/incidents/{incident_id}/report", response_class=PlainTextResponse)
def get_report(incident_id: str):
    try:
        return service.get(incident_id)["report"]
    except NotFound:
        raise HTTPException(404, "incident not found")


def _decide(incident_id: str, decision: str, body: DecisionIn):
    try:
        return summarize(service.decide(incident_id, decision, body.approver))
    except NotFound:
        raise HTTPException(404, "incident not found")
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@app.post("/incidents/{incident_id}/approve")
def approve(incident_id: str, body: DecisionIn = DecisionIn()):
    return _decide(incident_id, "approved", body)


@app.post("/incidents/{incident_id}/reject")
def reject(incident_id: str, body: DecisionIn = DecisionIn()):
    return _decide(incident_id, "rejected", body)
