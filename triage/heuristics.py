"""Offline reasoner: signature-based planning and diagnosis, no LLM needed.

Why it exists: it makes the whole pipeline runnable and testable offline, and it
is the fallback if an LLM call fails. It is NOT a measure of LLM quality - it is
a rule-based baseline. Compare it against a real LLM using eval/run_eval.py.
"""
from __future__ import annotations

import re

from .tools import call_key

CATEGORIES = {
    "oom_memory": "A process ran out of memory and was killed or is crashing",
    "disk_full": "A filesystem is full so writes fail",
    "db_connection_exhaustion": "The database has no free connection slots (pool exhausted or leaking client)",
    "db_slow_query": "A slow or unindexed query is saturating the database and causing timeouts",
    "db_lock_contention": "Database lock contention or deadlock is blocking updates",
    "bad_deploy": "A recent code release introduced a regression",
    "config_error": "A recent configuration change is invalid and the service cannot start",
    "certificate_expired": "A TLS certificate has expired",
    "dns_failure": "DNS resolution is failing (resolver problem or missing record)",
    "upstream_down": "A dependency this service calls is down",
    "cpu_runaway": "A runaway process or retry loop is saturating CPU",
}

ROOT_CAUSE_TEXT = {
    "oom_memory": "{service} is running out of memory and is being OOM-killed, causing restarts.",
    "disk_full": "A filesystem used by {service} is full, so writes fail with 'No space left on device'.",
    "db_connection_exhaustion": "The database is out of connection slots; sessions stuck 'idle in transaction' "
    "are holding them, so {service} cannot connect.",
    "db_slow_query": "An unindexed query (sequential scan on a large table) is very slow and is "
    "causing high latency and timeouts for {service}.",
    "db_lock_contention": "A blocking database session holds locks that other transactions wait on, "
    "so updates from {service} time out.",
    "bad_deploy": "A recent code deployment introduced a regression in {service}; errors began right after it.",
    "config_error": "A recent configuration change for {service} is invalid, so it fails to start.",
    "certificate_expired": "The TLS certificate used by {service} has expired, so TLS handshakes fail.",
    "dns_failure": "DNS resolution is failing for a name {service} depends on (resolver SERVFAIL / no such host).",
    "upstream_down": "{dependency} (a dependency of {service}) is down; calls to it are refused.",
    "cpu_runaway": "A runaway process is saturating CPU on the host used by {service}, starving other work.",
}

# (regex, weight). Each pattern counts once per piece of evidence.
RULES = {
    "oom_memory": [
        (r"OutOfMemoryError|java heap space|oom[- ]?kill|out of memory|killed process", 3.0),
        (r"exit code 137|OOMKilled", 3.0),
        (r"memory[^\n]{0,40}\b(9\d|100)%|\((9\d|100)%\)", 1.5),
        (r"gc overhead|garbage collection", 1.0),
    ],
    "disk_full": [
        (r"no space left on device|ENOSPC|disk full|disk quota exceeded", 3.0),
        (r"\b(9[5-9]|100)%\s+/", 2.0),
    ],
    "db_connection_exhaustion": [
        (r"too many connections|remaining connection slots|connection pool (exhausted|timeout)|too many clients", 3.0),
        (r"idle in transaction", 1.5),
        (r"unable to acquire (a )?connection|timeout waiting for connection", 2.0),
    ],
    "db_slow_query": [
        (r"seq(uential)? scan|full table scan|missing index|no usable index", 3.0),
        (r"query took \d{4,}\s*ms|slow quer(y|ies)", 1.5),
        (r"statement timeout|query (timeout|exceeded)", 1.5),
    ],
    "db_lock_contention": [
        (r"deadlock detected|lock wait timeout|could not obtain lock|waiting for (row |exclusive |share)?lock", 3.0),
        (r"blocked by|blocking_pid|blocked_pid", 1.5),
    ],
    "bad_deploy": [
        (r"deployed\s+\d+\s+minutes? ago[^\n]*type=code", 2.5),
        (r"NullPointerException|AttributeError|TypeError|KeyError|Traceback \(most recent|panic:|unhandled exception", 1.5),
        (r"after (the )?(deploy|release|rollout)|since (the )?(deploy|release)|regression", 2.0),
    ],
    "config_error": [
        (r"invalid (config|configuration)|missing required (key|config|setting|env)|"
         r"yaml[^\n]*(error|parse)|unknown (key|field) in config|failed to (load|parse) config", 3.0),
        (r"applied\s+\d+\s+minutes? ago[^\n]*type=config|type=config", 2.0),
    ],
    "certificate_expired": [
        (r"certificate (has )?expired|x509:[^\n]*expired|tls: bad certificate|certificate verify failed", 3.0),
        (r"expired\s+\d+\s+(days?|hours?|minutes?) ago|\bEXPIRED\b", 3.0),
    ],
    "dns_failure": [
        (r"no such host|temporary failure in name resolution|name or service not known|"
         r"could not resolve host|dns (lookup|resolution) (failed|timeout)|server misbehaving", 3.0),
        (r"servfail|nxdomain", 3.0),
    ],
    "upstream_down": [
        (r"connection refused|econnrefused|no healthy upstream|circuit breaker open", 2.5),
        (r"active:\s*(failed|inactive)", 3.0),
    ],
    "cpu_runaway": [
        (r"^\s*\d+\s+\S+\s+(?:\d{3,}|9\d)(?:\.\d+)?\s", 2.5),
        (r"retry\s+\d{3,}|infinite loop|busy loop|retry storm|no progress|exceeded expected runtime", 2.5),
        (r"load average:\s*\d{2,}", 1.0),
    ],
}

DB_QUERIES = {
    "db_connections": "SELECT application, state, count FROM db_connections ORDER BY count DESC",
    "slow_queries": "SELECT query, calls, mean_ms, plan_hint FROM slow_queries ORDER BY mean_ms DESC LIMIT 5",
    "lock_waits": "SELECT * FROM lock_waits ORDER BY wait_seconds DESC LIMIT 5",
}

_DEP_PATTERNS = [
    re.compile(r"\b([a-z][a-z0-9]*(?:-[a-z0-9]+)+):(\d{2,5})\b"),
    re.compile(r"circuit breaker \w+ for ([a-z][a-z0-9]*(?:-[a-z0-9]+)+)", re.I),
]

CONFIDENCE_THRESHOLD = 0.65  # below this the agent gathers more evidence
ESCALATE_BELOW = 0.5  # below this the agent escalates instead of proposing a fix


def _diag(name: str, target: str | None = None) -> dict:
    args = {"name": name}
    if target:
        args["target"] = target
    return {"tool": "run_diagnostic", "args": args}


def _db(key: str) -> dict:
    return {"tool": "query_db", "args": {"sql": DB_QUERIES[key]}}


def alert_text(alert: dict) -> str:
    labels = " ".join(f"{k}={v}" for k, v in (alert.get("labels") or {}).items())
    return " ".join([alert.get("title", ""), alert.get("description", ""), alert.get("service", ""), labels])


def plan_initial(alert: dict) -> list:
    service = alert.get("service") or "unknown"
    text = alert_text(alert).lower()
    calls = [
        {"tool": "read_logs", "args": {"service": service, "lines": 60}},
        _diag("service_status", service),
    ]

    def hit(pattern: str) -> bool:
        return re.search(pattern, text) is not None

    if hit(r"memory|oom|heap|restart|crashloop"):
        calls.append(_diag("memory_usage"))
    if hit(r"disk|space|storage|write (fail|error)|filesystem|volume"):
        calls.append(_diag("disk_usage"))
    if hit(r"\bcpu\b|load|saturat"):
        calls.append(_diag("cpu_top"))
    if hit(r"database|\bdb\b|sql|postgres|mysql|query|latency|timeout|slow|connection"):
        calls.append(_db("db_connections"))
        calls.append(_db("slow_queries"))
    if hit(r"lock|deadlock|blocked"):
        calls.append(_db("lock_waits"))
    if hit(r"deploy|release|rollout|version|regress|config|change"):
        calls.append(_diag("recent_deploys"))
    if hit(r"cert|tls|ssl|handshake|https"):
        calls.append(_diag("cert_expiry"))
    if hit(r"dns|resolve|\bhost\b|unreachable|\bname\b|reach"):
        calls.append(_diag("dns_check"))
        calls.append(_diag("network_connectivity"))
    return _dedupe(calls)[:5]


def _dedupe(calls: list) -> list:
    seen, out = set(), []
    for c in calls:
        k = call_key(c)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def discover_dependencies(evidence: list, service: str) -> list:
    """Find other services named in successful tool output (e.g. 'connection refused to pricing-service:8080')."""
    found = []
    for ev in evidence:
        if ev.get("error"):
            continue
        for rx in _DEP_PATTERNS:
            for m in rx.finditer(ev["output"]):
                name = m.group(1)
                if name != service and name not in found:
                    found.append(name)
    return found


def plan_followup(state: dict, per_round: int = 3) -> list:
    """Pick the next most useful tools that have not been run yet."""
    service = state["alert"].get("service") or "unknown"
    evidence = state.get("evidence", [])
    done = {ev["key"] for ev in evidence}
    db_unavailable = any(
        ev["call"]["tool"] == "query_db" and ev.get("error") and "no database" in ev["output"].lower()
        for ev in evidence
    )

    candidates = []
    for dep in discover_dependencies(evidence, service)[:2]:
        candidates.append(_diag("service_status", dep))
        candidates.append({"tool": "read_logs", "args": {"service": dep, "lines": 40}})
    candidates += [
        _diag("recent_deploys"),
        _diag("memory_usage"),
        _diag("disk_usage"),
        _db("db_connections"),
        _db("lock_waits"),
        _db("slow_queries"),
        _diag("dns_check"),
        _diag("cert_expiry"),
        _diag("network_connectivity"),
        _diag("cpu_top"),
        _diag("listening_ports"),
    ]

    picked, picked_db = [], False
    for call in candidates:
        if call_key(call) in done:
            continue
        if call["tool"] == "query_db":
            if db_unavailable or picked_db:
                continue
            picked_db = True
        picked.append(call)
        if len(picked) >= per_round:
            break
    return picked


def score_evidence(evidence: list):
    totals = {c: 0.0 for c in RULES}
    hits = {c: [] for c in RULES}
    sources = {c: set() for c in RULES}
    for ev in evidence:
        if ev.get("error"):
            continue
        for category, rules in RULES.items():
            for pattern, weight in rules:
                m = re.search(pattern, ev["output"], re.I | re.M)
                if m:
                    totals[category] += weight
                    hits[category].append((ev["id"], " ".join(m.group(0).split())[:80]))
                    sources[category].add(ev["id"])
    return totals, hits, sources


def diagnose(state: dict) -> dict:
    alert = state["alert"]
    service = alert.get("service") or "the service"
    evidence = state.get("evidence", [])
    totals, hits, sources = score_evidence(evidence)
    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    (best, s1), (second, s2) = ranked[0], ranked[1]

    if s1 < 2.0:
        return {
            "category": "unknown",
            "root_cause": "No known failure signature matched the evidence collected so far.",
            "confidence": 0.2,
            "rationale": f"Collected {len(evidence)} pieces of evidence; none matched a known failure signature.",
            "evidence_ids": [],
            "needs_more_evidence": True,
            "details": {},
        }

    margin = (s1 - s2) / s1
    corroboration = min(2, len(sources[best]) - 1)
    confidence = min(0.95, 0.3 + 0.07 * s1 + 0.1 * margin + 0.05 * corroboration)
    deps = discover_dependencies(evidence, alert.get("service", ""))
    dependency = deps[0] if deps else "a dependency"
    root_cause = ROOT_CAUSE_TEXT[best].format(service=service, dependency=dependency)

    shown = ", ".join(f"{eid}: \"{snip}\"" for eid, snip in hits[best][:4])
    rationale = f"Signals for '{best}': {shown}."
    if s2 > 0:
        rationale += f" Weaker competing hypothesis: '{second}' (score {s2:.1f} vs {s1:.1f})."
    return {
        "category": best,
        "root_cause": root_cause,
        "confidence": round(confidence, 2),
        "rationale": rationale,
        "evidence_ids": sorted(sources[best]),
        "needs_more_evidence": confidence < CONFIDENCE_THRESHOLD,
        "details": {"dependency": dependency if best == "upstream_down" else None},
    }
