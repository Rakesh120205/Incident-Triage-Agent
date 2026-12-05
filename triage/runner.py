"""Convenience helpers shared by the CLI, the API and the evaluation harness."""
from __future__ import annotations

import json
from pathlib import Path

from .approval import POLICIES
from .environment import LocalEnvironment, SimulatedEnvironment
from .graph import build_agent
from .llm import make_llm
from .state import new_state

SCENARIO_DIR = Path(__file__).resolve().parent.parent / "scenarios"


def load_scenario(path_or_id: str) -> dict:
    path = Path(path_or_id)
    if not path.exists():
        matches = sorted(SCENARIO_DIR.glob(f"{path_or_id}*.json"))
        if not matches:
            raise FileNotFoundError(f"scenario not found: {path_or_id}")
        path = matches[0]
    return json.loads(path.read_text())


def load_all_scenarios() -> list:
    paths = sorted(SCENARIO_DIR.glob("s*.json")) + sorted(SCENARIO_DIR.glob("h*.json"))
    scenarios = [json.loads(p.read_text()) for p in paths]
    for sc in scenarios:
        sc.setdefault("split", "dev")
    return scenarios


def run_alert(alert: dict, env, llm=None, approval="auto-reject", max_steps: int = 10) -> dict:
    llm = llm or make_llm()
    approval_fn = POLICIES[approval] if isinstance(approval, str) else approval
    agent = build_agent(llm, env, approval_fn)
    return agent.run(new_state(alert, max_steps=max_steps))


def run_scenario(scenario: dict, llm=None, approval="auto-reject", max_steps: int = 10) -> dict:
    env = SimulatedEnvironment(scenario.get("environment", {}))
    return run_alert(scenario["alert"], env, llm=llm, approval=approval, max_steps=max_steps)


def local_environment() -> LocalEnvironment:
    return LocalEnvironment()
