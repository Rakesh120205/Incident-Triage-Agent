"""Environments: where the agent's tools get their data.

SimulatedEnvironment -> fixtures from scenarios/*.json (tests, evaluation, demos)
LocalEnvironment     -> the machine the agent runs on (whitelisted, read-only commands)

Safety rules enforced here, not by the LLM:
  * SQL must be a single SELECT/WITH statement, and the connection is read-only.
  * Only whitelisted diagnostics run; targets must match a strict pattern.
  * No shell is ever used (subprocess with an argv list).
"""
from __future__ import annotations

import os
import re
import sqlite3
import subprocess
from pathlib import Path

MAX_OUTPUT_CHARS = 3000

DIAGNOSTIC_NAMES = (
    "disk_usage",
    "memory_usage",
    "cpu_top",
    "service_status",
    "listening_ports",
    "recent_deploys",
    "dns_check",
    "cert_expiry",
    "network_connectivity",
)

_SAFE_TARGET = re.compile(r"^[A-Za-z0-9_.@:-]{1,64}$")
_SAFE_SERVICE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|replace|vacuum|"
    r"truncate|grant|revoke|commit|rollback)\b",
    re.I,
)


class UnsafeSQLError(ValueError):
    """Raised when a query is not a single read-only statement."""


def validate_readonly_sql(sql: str) -> str:
    cleaned = (sql or "").strip().rstrip(";").strip()
    if not cleaned:
        raise UnsafeSQLError("empty query")
    if ";" in cleaned:
        raise UnsafeSQLError("multiple statements are not allowed")
    if not re.match(r"^(select|with)\b", cleaned, re.I):
        raise UnsafeSQLError("only SELECT queries are allowed")
    bad = _FORBIDDEN_SQL.search(cleaned)
    if bad:
        raise UnsafeSQLError(f"forbidden keyword: {bad.group(0)}")
    return cleaned


def truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"


def format_rows(columns: list, rows: list, limit: int = 25) -> str:
    shown = rows[:limit]
    table = [[str(c) for c in columns]] + [[str(v) for v in row] for row in shown]
    widths = [max(len(r[i]) for r in table) for i in range(len(columns))]
    lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in table]
    if len(rows) > limit:
        lines.append(f"... {len(rows) - limit} more rows")
    if not rows:
        lines.append("(0 rows)")
    return "\n".join(lines)


def _filter_lines(lines: list, pattern: str | None, count: int) -> str:
    if pattern:
        try:
            rx = re.compile(pattern, re.I)
        except re.error:
            rx = re.compile(re.escape(pattern), re.I)
        lines = [ln for ln in lines if rx.search(ln)]
    return "\n".join(lines[-count:])


def _check_target(target: str | None) -> None:
    if target is not None and not _SAFE_TARGET.match(target):
        raise ValueError(f"invalid target: {target!r}")


class Environment:
    """Interface the tools call. Subclasses must not execute anything state-changing."""

    def read_logs(self, service: str, pattern: str | None = None, lines: int = 60) -> str:
        raise NotImplementedError

    def run_diagnostic(self, name: str, target: str | None = None) -> str:
        raise NotImplementedError

    def query_db(self, sql: str) -> str:
        raise NotImplementedError


HEALTHY_DEFAULTS = {
    "disk_usage": (
        "Filesystem      Size  Used Avail Use% Mounted on\n"
        "/dev/sda1        50G   21G   27G  44% /\n"
        "tmpfs           3.9G     0  3.9G   0% /dev/shm"
    ),
    "memory_usage": (
        "              total   used   free  shared  buff/cache  available\n"
        "Mem:           7976   3310   1204     112        3461        4388\n"
        "Swap:             0      0      0"
    ),
    "cpu_top": (
        "  PID USER     %CPU %MEM COMMAND\n"
        "  912 app       3.1  4.2 /usr/bin/app-server\n"
        "  655 root      0.7  0.3 /usr/bin/containerd\n"
        "load average: 0.42, 0.51, 0.47"
    ),
    "service_status": "Active: active (running) since 3 days ago",
    "listening_ports": "State  Local Address:Port\nLISTEN 0.0.0.0:22\nLISTEN 0.0.0.0:8080",
    "recent_deploys": "No deployments or config changes in the last 24 hours.",
    "dns_check": "resolver 10.0.0.2: all test lookups OK (avg 2 ms)",
    "cert_expiry": "all monitored certificates valid for more than 30 days",
    "network_connectivity": "all probed endpoints reachable (rtt < 5 ms)",
}


class SimulatedEnvironment(Environment):
    """Serves data from a scenario fixture. Anything the fixture does not mention looks healthy."""

    def __init__(self, spec: dict):
        self.spec = spec or {}
        self._conn = None
        tables = (self.spec.get("db") or {}).get("tables")
        if tables:
            conn = sqlite3.connect(":memory:", check_same_thread=False)
            for name, table in tables.items():
                cols = ", ".join(table["columns"])
                conn.execute(f"CREATE TABLE {name} ({cols})")
                marks = ", ".join("?" for _ in table["columns"])
                conn.executemany(f"INSERT INTO {name} VALUES ({marks})", table["rows"])
            conn.commit()
            conn.execute("PRAGMA query_only = ON")
            self._conn = conn

    def read_logs(self, service, pattern=None, lines=60):
        if not _SAFE_SERVICE.match(service or ""):
            raise ValueError(f"invalid service name: {service!r}")
        logs = self.spec.get("logs", {})
        if service not in logs:
            raise LookupError(f"no logs available for service '{service}'")
        return _filter_lines(logs[service], pattern, max(1, min(int(lines), 200)))

    def run_diagnostic(self, name, target=None):
        if name not in DIAGNOSTIC_NAMES:
            raise ValueError(f"diagnostic '{name}' is not whitelisted")
        _check_target(target)
        data = self.spec.get("diagnostics", {}).get(name)
        if isinstance(data, dict):
            if target and target in data:
                return data[target]
            if target:
                return f"{target}: " + HEALTHY_DEFAULTS.get(name, "OK")
            return "\n".join(f"[{k}]\n{v}" for k, v in data.items())
        if isinstance(data, str):
            return data
        if name == "service_status" and target:
            return f"{target}: {HEALTHY_DEFAULTS['service_status']}"
        return HEALTHY_DEFAULTS[name]

    def query_db(self, sql):
        cleaned = validate_readonly_sql(sql)
        if self._conn is None:
            raise LookupError("no database configured for this environment")
        cur = self._conn.execute(cleaned)
        columns = [d[0] for d in cur.description or []]
        return format_rows(columns, cur.fetchmany(51))


class PastedEnvironment(SimulatedEnvironment):
    """Only the text the person pasted exists. Nothing else is invented as 'healthy'."""

    allowed_tools = ("read_logs",)

    def __init__(self, service: str, lines: list):
        super().__init__({"logs": {service: lines}})

    def run_diagnostic(self, name, target=None):
        if name not in DIAGNOSTIC_NAMES:
            raise ValueError(f"diagnostic '{name}' is not whitelisted")
        raise LookupError("not available: only the pasted text was provided, no live system to inspect")

    def query_db(self, sql):
        validate_readonly_sql(sql)
        raise LookupError("not available: no database is connected to pasted incidents")


_LOCAL_COMMANDS = {
    "disk_usage": ["df", "-h"],
    "memory_usage": ["free", "-m"],
    "cpu_top": ["ps", "aux", "--sort=-%cpu"],
    "listening_ports": ["ss", "-ltn"],
}


class LocalEnvironment(Environment):
    """The machine the agent runs on. Read-only, whitelisted commands only."""

    def __init__(self, log_dir: str | None = None, db_path: str | None = None):
        self.log_dir = Path(log_dir or os.environ.get("TRIAGE_LOG_DIR", "/var/log"))
        self.db_path = db_path or os.environ.get("TRIAGE_DB_PATH")

    def read_logs(self, service, pattern=None, lines=60):
        if not _SAFE_SERVICE.match(service or ""):
            raise ValueError(f"invalid service name: {service!r}")
        path = self.log_dir / f"{service}.log"
        if not path.is_file():
            raise LookupError(f"log file not found: {path}")
        text = path.read_text(errors="replace").splitlines()
        return _filter_lines(text, pattern, max(1, min(int(lines), 200)))

    def _run(self, argv: list, head: int | None = None) -> str:
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        except FileNotFoundError:
            return f"command not available: {argv[0]}"
        except subprocess.TimeoutExpired:
            return f"command timed out: {' '.join(argv)}"
        out = (proc.stdout or proc.stderr or "").rstrip()
        if head:
            out = "\n".join(out.splitlines()[:head])
        return out

    def run_diagnostic(self, name, target=None):
        if name not in DIAGNOSTIC_NAMES:
            raise ValueError(f"diagnostic '{name}' is not whitelisted")
        _check_target(target)
        if name in _LOCAL_COMMANDS:
            return self._run(_LOCAL_COMMANDS[name], head=15 if name == "cpu_top" else None)
        if name == "service_status":
            if not target:
                raise ValueError("service_status needs a target service")
            return self._run(["systemctl", "status", target, "--no-pager", "-n", "0"])
        return f"diagnostic '{name}' is not configured for LocalEnvironment"

    def query_db(self, sql):
        cleaned = validate_readonly_sql(sql)
        if not self.db_path:
            raise LookupError("no database configured (set TRIAGE_DB_PATH)")
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        try:
            cur = conn.execute(cleaned)
            columns = [d[0] for d in cur.description or []]
            return format_rows(columns, cur.fetchmany(51))
        finally:
            conn.close()
