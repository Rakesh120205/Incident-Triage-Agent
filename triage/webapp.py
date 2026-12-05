"""Local web UI server. Standard library only, so it runs without Flask or FastAPI.

    python -m triage.webapp                  # http://127.0.0.1:8000
    python -m triage.webapp --port 9000

Serves web/index.html and a small JSON API. Incidents run against the built-in simulated
scenarios; approving a fix records a dry run only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .graph import _graph_backend
from .llm import make_llm
from .environment import PastedEnvironment
from .runner import load_all_scenarios
from .service import IncidentService, NotFound

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/demo-data.json": ("demo-data.json", "application/json"),
}
MAX_BODY = 10_000
MAX_ANALYZE_BODY = 16_000
MAX_TEXT = 8_000
_INCIDENT_PATH = re.compile(r"^/api/incidents/(INC-[A-Z0-9]{8})(/decide)?$")


class RateLimiter:
    """Per-client and global caps so strangers cannot burn the model quota."""

    def __init__(self, per_client=None, per_day=None, window=3600):
        self.per_client = per_client or int(os.environ.get("ANALYZE_PER_HOUR", "8"))
        self.per_day = per_day or int(os.environ.get("ANALYZE_PER_DAY", "300"))
        self.window = window
        self._hits = defaultdict(deque)
        self._day = deque()
        self._lock = threading.Lock()

    def allow(self, client: str) -> bool:
        now = time.time()
        with self._lock:
            q = self._hits[client]
            while q and now - q[0] > self.window:
                q.popleft()
            while self._day and now - self._day[0] > 86400:
                self._day.popleft()
            if len(q) >= self.per_client or len(self._day) >= self.per_day:
                return False
            q.append(now)
            self._day.append(now)
            return True


def scenario_summary(sc: dict) -> dict:
    """What the UI may know about a scenario. The expected answer is deliberately left out."""
    return {
        "id": sc["id"],
        "split": sc.get("split", "dev"),
        "title": sc["alert"]["title"],
        "service": sc["alert"].get("service", "unknown"),
        "description": sc.get("description", ""),
        "alert": sc["alert"],
    }


def meta(llm) -> dict:
    return {
        "mode": "live",
        "llm": llm.name,
        "model": getattr(llm, "model", None),
        "engine": _graph_backend()[3],
    }


def make_handler(service: IncidentService, scenarios: list, limiter: RateLimiter | None = None):
    by_id = {s["id"]: s for s in scenarios}
    limiter = limiter or RateLimiter()

    class Handler(BaseHTTPRequestHandler):
        server_version = "TriageUI/0.1"

        def log_message(self, fmt, *args):
            if os.environ.get("TRIAGE_UI_LOG"):
                super().log_message(fmt, *args)

        # ---- helpers --------------------------------------------------------------
        def _send(self, code: int, payload, ctype: str = "application/json"):
            body = payload if isinstance(payload, bytes) else json.dumps(payload, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _error(self, code: int, message: str):
            self._send(code, {"error": message})

        def _client(self) -> str:
            fwd = self.headers.get("X-Forwarded-For") if os.environ.get("TRUST_PROXY") else None
            return (fwd.split(",")[0].strip() if fwd else self.client_address[0]) or "unknown"

        def _read_json(self, limit: int = MAX_BODY) -> dict:
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                raise ValueError("Content-Type must be application/json")
            length = int(self.headers.get("Content-Length") or 0)
            if length > limit:
                raise ValueError("request body too large")
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data

        def _same_origin(self) -> bool:
            origin = self.headers.get("Origin")
            if not origin:
                return True
            return urlparse(origin).netloc == self.headers.get("Host")

        # ---- routes ---------------------------------------------------------------
        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/api/meta":
                return self._send(200, meta(service.llm))
            if path == "/api/scenarios":
                return self._send(200, [scenario_summary(s) for s in scenarios])
            if path == "/api/incidents":
                return self._send(200, service.list())
            match = _INCIDENT_PATH.match(path)
            if match and not match.group(2):
                try:
                    return self._send(200, service.get(match.group(1)))
                except NotFound:
                    return self._error(404, "incident not found")
            if path in STATIC_FILES:
                name, ctype = STATIC_FILES[path]
                file = WEB_DIR / name
                if not file.is_file():
                    return self._error(404, f"{name} not found. Run: python web/build_demo.py")
                return self._send(200, file.read_bytes(), ctype)
            return self._error(404, "not found")

        def do_POST(self):
            path = urlparse(self.path).path
            if not self._same_origin():
                return self._error(403, "cross-origin requests are not allowed")
            try:
                body = self._read_json(MAX_ANALYZE_BODY if path == "/api/analyze" else MAX_BODY)
            except (ValueError, json.JSONDecodeError) as exc:
                return self._error(400, str(exc))

            if path == "/api/run":
                scenario_id = body.get("scenario")
                if scenario_id not in by_id:
                    return self._error(404, f"unknown scenario: {scenario_id!r}")
                try:
                    state = service.submit(by_id[scenario_id]["alert"], scenario=scenario_id)
                except Exception as exc:  # surface the reason instead of a blank page
                    return self._error(500, f"{type(exc).__name__}: {exc}")
                return self._send(200, state)

            if path == "/api/analyze":
                title = str(body.get("title") or "").strip()[:200]
                text = str(body.get("text") or "")[:MAX_TEXT]
                if len(title) < 3:
                    return self._error(400, "describe the alert in a few words")
                if not limiter.allow(self._client()):
                    return self._error(429, "Sherlog is busy. This demo allows a few investigations per hour. Try again later.")
                lines = [ln[:400] for ln in text.splitlines() if ln.strip()][:200]
                alert = {"title": title, "service": "pasted-incident",
                         "description": (lines[0][:240] if lines else "Alert described by a person; no logs pasted."),
                         "labels": {"source": "pasted"}}
                try:
                    state = service.submit(alert, env=PastedEnvironment("pasted-incident", lines or ["(no logs were pasted)"]))
                except Exception as exc:
                    return self._error(500, f"{type(exc).__name__}: {exc}")
                return self._send(200, state)

            match = _INCIDENT_PATH.match(path)
            if match and match.group(2):
                decision = body.get("decision")
                if decision not in ("approved", "rejected"):
                    return self._error(400, "decision must be 'approved' or 'rejected'")
                approver = str(body.get("approver") or "reviewer")[:60]
                try:
                    return self._send(200, service.decide(match.group(1), decision, approver))
                except NotFound:
                    return self._error(404, "incident not found")
                except ValueError as exc:
                    return self._error(409, str(exc))
            return self._error(404, "not found")

    return Handler


def create_server(host: str = "127.0.0.1", port: int = 8000, llm=None) -> ThreadingHTTPServer:
    service = IncidentService(llm=llm or make_llm())
    return ThreadingHTTPServer((host, port), make_handler(service, load_all_scenarios()))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Incident Triage Agent web UI")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 only if you understand it exposes the UI to your network")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    args = ap.parse_args(argv)
    server = create_server(args.host, args.port)
    print(f"Incident Triage Agent UI: http://{args.host}:{args.port}   (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
