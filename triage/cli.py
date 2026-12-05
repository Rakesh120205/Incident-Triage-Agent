"""Command line: python -m triage.cli --scenario s01_oom"""
from __future__ import annotations

import argparse
import json
import sys

from .runner import load_all_scenarios, load_scenario, local_environment, run_alert, run_scenario
from .llm import make_llm


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="AI Incident Triage Agent")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--scenario", help="scenario id or path (e.g. s01_oom)")
    src.add_argument("--alert", help="path to an alert JSON file (uses the LOCAL machine's tools)")
    src.add_argument("--list", action="store_true", help="list built-in scenarios")
    p.add_argument("--approval", default="auto-reject", choices=["auto-reject", "auto-approve", "interactive"],
                   help="how to answer the approval gate (default: auto-reject)")
    p.add_argument("--llm", default=None, help="heuristic (default) or openai_compat; see README")
    p.add_argument("--json", action="store_true", help="print the final state as JSON instead of the report")
    args = p.parse_args(argv)

    if args.list:
        for s in load_all_scenarios():
            print(f"{s['id']:<22} {s['description']}")
        return 0

    llm = make_llm(args.llm)
    if args.scenario:
        state = run_scenario(load_scenario(args.scenario), llm=llm, approval=args.approval)
    else:
        with open(args.alert) as fh:
            alert = json.load(fh)
        state = run_alert(alert, local_environment(), llm=llm, approval=args.approval)

    print(json.dumps(state, indent=2, default=str) if args.json else state["report"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
