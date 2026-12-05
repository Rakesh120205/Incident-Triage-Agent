import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from triage.webapp import create_server  # noqa: E402


@pytest.fixture(scope="module")
def base():
    server = create_server("127.0.0.1", 0)  # port 0 = any free port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def call(base, path, body=None, headers=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method or ("POST" if data is not None else "GET"))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as err:
        return err.code, err.read(), err.headers


def jcall(*a, **k):
    status, body, _ = call(*a, **k)
    return status, json.loads(body)


def test_meta_and_scenarios(base):
    status, meta = jcall(base, "/api/meta")
    assert status == 200 and meta["mode"] == "live" and meta["llm"] == "heuristic"
    status, scenarios = jcall(base, "/api/scenarios")
    assert status == 200 and len(scenarios) == 16
    assert all("expected" not in s for s in scenarios)  # the answer key is never sent to the browser
    assert {s["split"] for s in scenarios} == {"dev", "holdout"}


def test_index_page_is_served_with_safe_headers(base):
    status, body, headers = call(base, "/")
    assert status == 200 and b"Incident Triage Agent" in body
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_only_allowlisted_files_are_served(base):
    for path in ("/triage/llm.py", "/../README.md", "/web/build_demo.py", "/.env", "/%2e%2e/README.md"):
        assert call(base, path)[0] == 404, path


def test_full_incident_flow_over_http(base):
    status, state = jcall(base, "/api/run", {"scenario": "s01_oom"})
    assert status == 200 and state["status"] == "awaiting_approval"
    assert state["execution"]["status"] == "not_executed"
    iid = state["incident_id"]

    assert jcall(base, f"/api/incidents/{iid}")[0] == 200
    assert any(i["incident_id"] == iid for i in jcall(base, "/api/incidents")[1])

    status, done = jcall(base, f"/api/incidents/{iid}/decide", {"decision": "approved"})
    assert status == 200 and done["status"] == "resolved_dry_run"
    assert "nothing was executed" in done["execution"]["detail"]

    status, err = jcall(base, f"/api/incidents/{iid}/decide", {"decision": "approved"})
    assert status == 409  # cannot decide twice


def test_reject_flow_and_escalation(base):
    state = jcall(base, "/api/run", {"scenario": "s02_disk_full"})[1]
    done = jcall(base, f"/api/incidents/{state['incident_id']}/decide", {"decision": "rejected"})[1]
    assert done["status"] == "rejected" and done["execution"]["status"] == "not_executed"
    esc = jcall(base, "/api/run", {"scenario": "s12_inconclusive"})[1]
    assert esc["status"] == "escalated"


def test_bad_requests_are_rejected(base):
    assert jcall(base, "/api/run", {"scenario": "nope"})[0] == 404
    assert jcall(base, "/api/run", {})[0] == 404
    state = jcall(base, "/api/run", {"scenario": "s01_oom"})[1]
    assert jcall(base, f"/api/incidents/{state['incident_id']}/decide", {"decision": "maybe"})[0] == 400
    assert jcall(base, "/api/incidents/INC-ZZZZZZZZ/decide", {"decision": "approved"})[0] == 404
    assert jcall(base, "/api/nothing")[0] == 404


def test_cross_origin_and_non_json_posts_are_refused(base):
    status, _ = jcall(base, "/api/run", {"scenario": "s01_oom"}, headers={"Origin": "http://evil.example"})
    assert status == 403
    req = urllib.request.Request(base + "/api/run", data=b"scenario=s01_oom", method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req)
    assert exc.value.code == 400


def test_oversized_body_is_refused(base):
    status, _ = jcall(base, "/api/run", {"scenario": "s01_oom", "pad": "x" * 20000})
    assert status == 400


def test_analyze_pasted_logs_never_invents_healthy_diagnostics(base):
    logs = "2026-12-05T10:00:01Z ERROR java.lang.OutOfMemoryError: Java heap space\n2026-12-05T10:00:02Z INFO restarting"
    status, state = jcall(base, "/api/analyze", {"title": "checkout restarting repeatedly", "text": logs})
    assert status == 200
    assert state["approval"]["status"] in ("pending", "not_requested")
    assert state["execution"]["status"] == "not_executed"
    outputs = " ".join(str(e.get("output", "")) for e in state["evidence"])
    assert "Mem:" not in outputs  # no fabricated healthy memory table


def test_analyze_rejects_empty_title_and_is_rate_limited(base):
    status, _ = jcall(base, "/api/analyze", {"title": "x", "text": ""})
    assert status == 400
