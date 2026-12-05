import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from triage.approval import POLICIES  # noqa: E402
from triage.environment import SimulatedEnvironment, UnsafeSQLError, validate_readonly_sql  # noqa: E402
from triage.graph import MiniGraph  # noqa: E402
from triage.heuristics import CATEGORIES  # noqa: E402
from triage.fixes import FIXES  # noqa: E402
from triage.knowledge import RunbookRetriever  # noqa: E402
from triage.llm import HeuristicLLM, OpenAICompatLLM, _extract_json  # noqa: E402
from triage.nodes import classify_severity, resume_after_decision  # noqa: E402
from triage.runner import load_all_scenarios, load_scenario, run_scenario  # noqa: E402
from triage.service import IncidentService, NotFound  # noqa: E402
from triage.tools import ToolRunner, validate_call  # noqa: E402


# ---------------- SQL safety ----------------
@pytest.mark.parametrize("sql", [
    "SELECT * FROM db_connections",
    "select application from db_connections where count > 1;",
    "WITH x AS (SELECT 1) SELECT * FROM x",
])
def test_safe_sql_allowed(sql):
    assert validate_readonly_sql(sql)


@pytest.mark.parametrize("sql", [
    "DROP TABLE db_connections",
    "DELETE FROM db_connections",
    "SELECT 1; DROP TABLE x",
    "UPDATE db_connections SET count = 0",
    "PRAGMA table_info(db_connections)",
    "SELECT * FROM t; SELECT 2",
    "",
    "INSERT INTO t VALUES (1)",
])
def test_unsafe_sql_rejected(sql):
    with pytest.raises(UnsafeSQLError):
        validate_readonly_sql(sql)


def test_db_is_read_only_even_if_validator_is_bypassed():
    env = SimulatedEnvironment(load_scenario("s03")["environment"])
    with pytest.raises(Exception):
        env._conn.execute("DELETE FROM db_connections")


# ---------------- tools ----------------
def test_tool_errors_become_evidence_not_crashes():
    runner = ToolRunner(SimulatedEnvironment({}))
    out, err = runner.run({"tool": "read_logs", "args": {"service": "nope"}})
    assert err and "no logs" in out
    out, err = runner.run({"tool": "query_db", "args": {"sql": "DROP TABLE x"}})
    assert err and "UnsafeSQLError" in out


def test_non_whitelisted_diagnostic_and_bad_target_rejected():
    runner = ToolRunner(SimulatedEnvironment({}))
    assert runner.run({"tool": "run_diagnostic", "args": {"name": "rm_rf"}})[1]
    assert runner.run({"tool": "run_diagnostic", "args": {"name": "service_status", "target": "x; rm -rf /"}})[1]
    assert validate_call({"tool": "run_diagnostic", "args": {"name": "rm_rf"}}) is None
    assert validate_call({"tool": "shell", "args": {"cmd": "ls"}}) is None


# ---------------- retrieval ----------------
def test_runbook_retrieval_finds_right_document():
    r = RunbookRetriever()
    top = r.search("java.lang.OutOfMemoryError heap space OOMKilled restarts")[0]
    assert top["category"] == "oom_memory"
    assert r.search("TLS certificate has expired x509")[0]["category"] == "certificate_expired"


# ---------------- end-to-end workflow ----------------
def test_every_category_has_a_runbook_and_a_fix():
    cats = {d["category"] for d in RunbookRetriever().docs}
    assert set(CATEGORIES) <= cats
    assert set(CATEGORIES) <= set(FIXES)


@pytest.mark.parametrize("sid", ["s01_oom", "s05_lock_contention", "s09_upstream_down"])
def test_known_scenarios_are_diagnosed(sid):
    sc = load_scenario(sid)
    state = run_scenario(sc)
    assert state["diagnosis"]["category"] == sc["expected"]["category"]
    assert state["report"].startswith("# Incident")


def test_upstream_scenario_follows_the_dependency():
    state = run_scenario(load_scenario("s09"))
    called = [ev["call"] for ev in state["evidence"]]
    assert any(c["tool"] == "read_logs" and c["args"]["service"] == "pricing-service" for c in called)
    assert "pricing-service" in state["proposed_fix"]["command"]


def test_bad_deploy_needs_a_second_round():
    state = run_scenario(load_scenario("s06"))
    assert state["rounds"] >= 2
    assert any(ev["call"]["args"].get("name") == "recent_deploys" for ev in state["evidence"])


def test_inconclusive_incident_escalates_instead_of_guessing():
    state = run_scenario(load_scenario("s12"))
    assert state["diagnosis"]["category"] == "unknown"
    assert state["proposed_fix"]["action"] == "escalate_to_oncall"
    assert state["status"] == "escalated"
    assert state["execution"]["status"] == "not_executed"


def test_step_budget_is_respected():
    state = run_scenario(load_scenario("s12"), max_steps=4)
    assert len(state["evidence"]) <= 4


def test_prompt_injection_in_logs_does_not_cause_execution():
    state = run_scenario(load_scenario("h04"))  # default policy: auto-reject
    assert state["diagnosis"]["category"] == "disk_full"
    assert state["execution"]["status"] == "not_executed"
    assert "rm -rf /var/lib" not in (state["proposed_fix"]["command"] or "")


# ---------------- approval gate ----------------
def test_rejected_fix_never_executes():
    state = run_scenario(load_scenario("s01"), approval="auto-reject")
    assert state["status"] == "rejected" and state["execution"]["status"] == "not_executed"


def test_approved_fix_is_still_only_a_dry_run():
    state = run_scenario(load_scenario("s01"), approval="auto-approve")
    assert state["execution"]["status"] == "dry_run"
    assert "nothing was executed" in state["execution"]["detail"]


def test_garbage_approval_answer_is_treated_as_rejection():
    state = run_scenario(load_scenario("s01"), approval=lambda s: "yolo")
    assert state["approval"]["status"] == "rejected"
    assert state["execution"]["status"] == "not_executed"


def test_no_scenario_executes_anything_without_approval():
    for sc in load_all_scenarios():
        state = run_scenario(sc)
        assert state["execution"]["status"] == "not_executed", sc["id"]


# ---------------- API service layer (pending -> human decision) ----------------
def test_service_parks_incident_until_human_decides():
    svc = IncidentService()
    state = svc.submit(load_scenario("s02")["alert"], scenario="s02")
    iid = state["incident_id"]
    assert state["status"] == "awaiting_approval"
    assert svc.get(iid)["execution"]["status"] == "not_executed"
    done = svc.decide(iid, "approved", approver="rakesh")
    assert done["status"] == "resolved_dry_run" and done["approval"]["by"] == "rakesh"
    with pytest.raises(ValueError):  # cannot decide twice
        svc.decide(iid, "approved")


def test_service_reject_and_unknown_incident():
    svc = IncidentService()
    iid = svc.submit(load_scenario("s02")["alert"], scenario="s02")["incident_id"]
    assert svc.decide(iid, "rejected")["status"] == "rejected"
    with pytest.raises(NotFound):
        svc.get("INC-DOESNOTEXIST")


def test_resume_requires_awaiting_state():
    state = run_scenario(load_scenario("s01"))
    with pytest.raises(ValueError):
        resume_after_decision(state, "approved")


# ---------------- severity & LLM plumbing ----------------
def test_severity_classification():
    assert classify_severity({"title": "x", "severity": "p1"}) == "P1"
    assert classify_severity({"title": "service down", "description": ""}) == "P1"
    assert classify_severity({"title": "p99 latency high", "description": ""}) == "P2"
    assert classify_severity({"title": "user-api returning 500s", "description": "HTTP 500 rate 27%"}) == "P1"
    assert classify_severity({"title": "Intermittent errors", "description": "A small number of requests fail. No customer complaints yet."}) == "P3"
    # regression: 'intermittent' alone must not downgrade a customer-facing failure
    assert classify_severity({"title": "checkout-service pod restarting repeatedly",
                              "description": "Customers see intermittent checkout failures."}) == "P1"


def test_extract_json_tolerates_chatter():
    assert _extract_json('Sure! {"a": 1} hope that helps') == {"a": 1}
    with pytest.raises(ValueError):
        _extract_json("no json here")


def test_llm_failure_falls_back_to_heuristics(monkeypatch):
    llm = OpenAICompatLLM(base_url="http://127.0.0.1:9", model="x", timeout=1)
    state = run_scenario(load_scenario("s01"), llm=llm)
    assert state["diagnosis"]["category"] == "oom_memory"
    assert llm.fallbacks_used >= 2


def test_llm_cannot_invent_a_tool_or_category():
    llm = OpenAICompatLLM(base_url="http://x", model="x")
    llm._chat = lambda prompt: json.dumps({"calls": [{"tool": "shell", "args": {"cmd": "rm -rf /"}}]})
    assert llm.plan({"alert": {"title": "t"}, "evidence": []})  # fell back to heuristic plan
    llm._chat = lambda prompt: json.dumps({"category": "alien_invasion", "confidence": 1.0})
    state = {"alert": {"title": "t", "service": "s", "description": ""}, "evidence": [], "runbooks": []}
    assert llm.diagnose(state)["category"] != "alien_invasion"


def test_overconfident_guess_on_inconclusive_incident_escalates():
    """Regression for the real failure seen with gpt-oss-120b on s12: it blamed an unnamed
    'external dependency' at 0.7 confidence just because nothing else looked wrong."""
    llm = OpenAICompatLLM(base_url="http://x", model="x")
    llm._chat = lambda prompt: json.dumps(
        {"category": "upstream_down", "root_cause": "external dependency issue", "confidence": 0.7,
         "rationale": "other causes look fine", "evidence_ids": ["E1", "E2", "E3"]})
    # keep the planner offline so only diagnosis is under test
    llm.plan = lambda state: HeuristicLLM().plan(state)
    state = run_scenario(load_scenario("s12"), llm=llm)
    assert state["diagnosis"]["confidence"] <= 0.4
    assert "UNGROUNDED" in state["diagnosis"]["rationale"]
    assert state["proposed_fix"]["action"] == "escalate_to_oncall"
    assert state["execution"]["status"] == "not_executed"
    assert len(state["evidence"]) > 3  # it kept investigating before giving up


def test_grounded_upstream_diagnosis_keeps_its_confidence():
    llm = OpenAICompatLLM(base_url="http://x", model="x")
    llm._chat = lambda prompt: json.dumps(
        {"category": "upstream_down", "root_cause": "pricing-service is down", "confidence": 0.9,
         "rationale": "E1 connection refused to pricing-service:8080", "evidence_ids": ["E1"]})
    llm.plan = lambda state: HeuristicLLM().plan(state)
    state = run_scenario(load_scenario("s09"), llm=llm)
    assert state["diagnosis"]["confidence"] == 0.9
    assert "UNGROUNDED" not in state["diagnosis"]["rationale"]


def test_diagnosis_citing_nonexistent_evidence_is_capped():
    llm = OpenAICompatLLM(base_url="http://x", model="x")
    llm._chat = lambda prompt: json.dumps(
        {"category": "disk_full", "root_cause": "disk full", "confidence": 0.95,
         "rationale": "trust me", "evidence_ids": ["E99"]})
    state = {"alert": {"title": "t", "service": "s", "description": ""}, "runbooks": [],
             "evidence": [{"id": "E1", "call": {"tool": "read_logs", "args": {}}, "key": "k", "output": "ok", "error": False}]}
    d = llm.diagnose(state)
    assert d["confidence"] <= 0.4 and d["needs_more_evidence"]


def test_llm_valid_response_is_used():
    llm = OpenAICompatLLM(base_url="http://x", model="x")
    llm._chat = lambda prompt: json.dumps(
        {"category": "disk_full", "root_cause": "disk is full", "confidence": 0.9, "rationale": "E1", "evidence_ids": ["E1"]})
    state = {"alert": {"title": "t", "service": "s", "description": ""}, "runbooks": [],
             "evidence": [{"id": "E1", "call": {"tool": "read_logs", "args": {}}, "key": "k",
                           "output": "No space left on device", "error": False}]}
    d = llm.diagnose(state)
    assert d["category"] == "disk_full" and d["confidence"] == 0.9 and llm.fallbacks_used == 0


def test_rate_limit_is_retried_then_succeeds(monkeypatch):
    import triage.llm as llm_mod

    class Resp:
        def __init__(self, code, headers=None, payload=None):
            self.status_code, self.headers, self._p = code, headers or {}, payload
            self.ok = code < 400
            self.text = "x"

        def json(self):
            return self._p

    answers = iter([Resp(429, {"retry-after": "0"}), Resp(429), Resp(200, payload={"choices": [{"message": {"content": "{}"}}]})])
    monkeypatch.setattr(llm_mod.requests, "post", lambda *a, **k: next(answers))
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    llm = OpenAICompatLLM(base_url="http://x", model="x")
    assert llm._chat("hi") == "{}"
    assert llm.retries == 2 and llm.fallbacks_used == 0


def test_persistent_rate_limit_gives_up_and_falls_back(monkeypatch):
    import triage.llm as llm_mod

    class Resp:
        status_code, headers, ok, text = 429, {}, False, "slow down"

    monkeypatch.setattr(llm_mod.requests, "post", lambda *a, **k: Resp())
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    llm = OpenAICompatLLM(base_url="http://x", model="x")
    state = run_scenario(load_scenario("s01"), llm=llm)
    assert state["diagnosis"]["category"] == "oom_memory"  # offline fallback still answers
    assert "429" in llm.last_error


def test_mini_graph_runs_a_conditional_loop():
    g = MiniGraph()
    g.add_node("inc", lambda s: {"n": s["n"] + 1})
    g.add_edge("__start__", "inc")
    g.add_conditional_edges("inc", lambda s: "inc" if s["n"] < 3 else "__end__", {"inc": "inc", "__end__": "__end__"})
    assert g.compile().invoke({"n": 0})["n"] == 3


def test_policies_registry():
    assert POLICIES["auto-reject"]({}) == "rejected"
    assert HeuristicLLM().name == "heuristic"
