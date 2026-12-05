"""Fixed table of remediation proposals, keyed by diagnosed category.

The LLM never writes commands. It only picks a category; the proposal comes from
this table. Nothing here is executed: commands are shown to a human, and even
after approval the executor only records a DRY RUN.
"""
from __future__ import annotations

FIXES = {
    "oom_memory": {
        "action": "restart_with_higher_memory_limit",
        "summary": "Restart the affected pods and raise the memory limit; capture a heap dump if one is still running.",
        "command": "kubectl rollout restart deployment/{service}",
        "risk": "medium",
        "follow_up": "Investigate the leak (heap dump) and roll back the release if it began with a deploy.",
    },
    "disk_full": {
        "action": "rotate_and_compress_logs",
        "summary": "Rotate and compress logs and remove confirmed-safe temp files on the full filesystem.",
        "command": "logrotate -f /etc/logrotate.conf && journalctl --vacuum-size=500M",
        "risk": "low",
        "follow_up": "Add a disk usage alert at 80% and review log retention.",
    },
    "db_connection_exhaustion": {
        "action": "terminate_idle_in_transaction_sessions",
        "summary": "Terminate sessions stuck 'idle in transaction' for more than 10 minutes.",
        "command": "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE state = 'idle in transaction' AND state_change < now() - interval '10 minutes'",
        "risk": "medium",
        "follow_up": "Fix the leaking client (missing commit/close) and cap its pool size.",
    },
    "db_slow_query": {
        "action": "add_missing_index",
        "summary": "Add the missing index (concurrently) for the slow query, or rewrite the query.",
        "command": "CREATE INDEX CONCURRENTLY <index_name> ON <table> (<expression>)  -- review the plan first",
        "risk": "medium",
        "follow_up": "Review the query plan with EXPLAIN ANALYZE before and after.",
    },
    "db_lock_contention": {
        "action": "terminate_blocking_session",
        "summary": "Terminate the blocking session if it is a safe, restartable batch job.",
        "command": "SELECT pg_terminate_backend(<blocking_pid>)  -- pid from the lock_waits evidence",
        "risk": "medium",
        "follow_up": "Reschedule the batch job off-peak and process it in smaller transactions.",
    },
    "bad_deploy": {
        "action": "rollback_deployment",
        "summary": "Roll back {service} to the previous release.",
        "command": "kubectl rollout undo deployment/{service}",
        "risk": "medium",
        "follow_up": "Fix forward with a regression test for the failing code path.",
    },
    "config_error": {
        "action": "revert_config_change",
        "summary": "Revert the most recent configuration change for {service} and restart it.",
        "command": "git revert <config-commit> && deploy-config {service}",
        "risk": "low",
        "follow_up": "Add config validation to the pipeline.",
    },
    "certificate_expired": {
        "action": "renew_certificate",
        "summary": "Renew the expired certificate and reload the TLS terminator.",
        "command": "certbot renew --force-renewal && systemctl reload {service}",
        "risk": "medium",
        "follow_up": "Add certificate expiry monitoring (30/14/7 days) and fix renewal automation.",
    },
    "dns_failure": {
        "action": "fail_over_dns_resolver",
        "summary": "Fail over to a healthy resolver or restart the failing resolver.",
        "command": "kubectl rollout restart deployment/coredns -n kube-system",
        "risk": "medium",
        "follow_up": "Check recent DNS record changes and resolver health.",
    },
    "upstream_down": {
        "action": "restart_dependency",
        "summary": "Fix the startup failure of {dependency}, then restart it.",
        "command": "systemctl restart {dependency}",
        "risk": "medium",
        "follow_up": "Read {dependency}'s logs for why it exited before restarting it repeatedly.",
    },
    "cpu_runaway": {
        "action": "terminate_runaway_process",
        "summary": "Send SIGTERM to the runaway process and let the scheduler re-run the job.",
        "command": "kill -TERM <pid>  -- pid from the cpu_top evidence",
        "risk": "medium",
        "follow_up": "Add a runtime limit and retry cap to the job.",
    },
}


def propose_fix(diagnosis: dict, alert: dict, escalate_below: float = 0.5) -> dict:
    category = diagnosis.get("category", "unknown")
    if category == "unknown" or category not in FIXES or diagnosis.get("confidence", 0) < escalate_below:
        return {
            "action": "escalate_to_oncall",
            "summary": "Evidence is not conclusive. Page the on-call engineer with this report.",
            "command": None,
            "risk": "none",
            "requires_approval": False,
            "follow_up": "Add the missing observability (logs/metrics) that would have identified the cause.",
        }
    fix = dict(FIXES[category])
    values = {
        "service": alert.get("service", "<service>"),
        "dependency": (diagnosis.get("details") or {}).get("dependency") or "<dependency>",
    }
    for key in ("summary", "command", "follow_up"):
        fix[key] = fix[key].format(**values)
    fix["requires_approval"] = True  # every state-changing proposal needs a human
    return fix
