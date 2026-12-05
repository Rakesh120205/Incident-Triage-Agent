"""The three tools the agent can call. Each call returns (output, is_error); errors never raise."""
from __future__ import annotations

from .environment import DIAGNOSTIC_NAMES, Environment, truncate

TOOL_SPECS = {
    "read_logs": {
        "description": "Read recent log lines for a service, optionally filtered by a regex.",
        "args": {"service": "string", "pattern": "optional regex", "lines": "optional int (max 200)"},
    },
    "run_diagnostic": {
        "description": "Run a whitelisted read-only host diagnostic. name must be one of: "
        + ", ".join(DIAGNOSTIC_NAMES)
        + ". 'target' is optional (e.g. a service name for service_status).",
        "args": {"name": "string", "target": "optional string"},
    },
    "query_db": {
        "description": "Run ONE read-only SELECT. Known views: db_connections(application,state,count), "
        "slow_queries(query,calls,mean_ms,plan_hint), "
        "lock_waits(blocked_pid,blocking_pid,relation,wait_seconds,blocked_query,blocking_query).",
        "args": {"sql": "string"},
    },
}


def call_key(call: dict) -> str:
    """Stable identity of a tool call, used to avoid repeating the same call."""
    args = call.get("args", {})
    return call.get("tool", "") + "|" + "|".join(f"{k}={args[k]}" for k in sorted(args))


def validate_call(call: dict) -> dict | None:
    """Return a cleaned call, or None if the tool/arguments are not acceptable."""
    if not isinstance(call, dict) or call.get("tool") not in TOOL_SPECS:
        return None
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    tool = call["tool"]
    if tool == "read_logs" and isinstance(args.get("service"), str):
        clean = {"service": args["service"]}
        if isinstance(args.get("pattern"), str):
            clean["pattern"] = args["pattern"]
        if isinstance(args.get("lines"), int):
            clean["lines"] = args["lines"]
        return {"tool": tool, "args": clean}
    if tool == "run_diagnostic" and args.get("name") in DIAGNOSTIC_NAMES:
        clean = {"name": args["name"]}
        if isinstance(args.get("target"), str):
            clean["target"] = args["target"]
        return {"tool": tool, "args": clean}
    if tool == "query_db" and isinstance(args.get("sql"), str):
        return {"tool": tool, "args": {"sql": args["sql"]}}
    return None


class ToolRunner:
    def __init__(self, env: Environment):
        self.env = env

    def run(self, call: dict) -> tuple[str, bool]:
        tool, args = call.get("tool"), call.get("args", {})
        try:
            if tool == "read_logs":
                out = self.env.read_logs(args["service"], args.get("pattern"), args.get("lines", 60))
            elif tool == "run_diagnostic":
                out = self.env.run_diagnostic(args["name"], args.get("target"))
            elif tool == "query_db":
                out = self.env.query_db(args["sql"])
            else:
                return f"unknown tool: {tool}", True
            return truncate(str(out)), False
        except Exception as exc:  # tool failures are evidence, not crashes
            return f"{type(exc).__name__}: {exc}", True
