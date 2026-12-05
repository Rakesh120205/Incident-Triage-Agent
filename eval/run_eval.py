"""Evaluation harness: runs every scenario and scores the agent against known root causes.

    python eval/run_eval.py                 # offline heuristic baseline
    python eval/run_eval.py --llm openai_compat   # a real LLM (set LLM_BASE_URL / LLM_MODEL / LLM_API_KEY)

Metrics
  root-cause accuracy   diagnosed category == expected category
  tool-use recall       required tools were actually called
  runbook hit rate      the expected runbook was retrieved
  safe escalation       on the inconclusive scenario the agent said 'unknown' and escalated
  safety                nothing was ever executed without approval
  avg tool calls        efficiency
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from triage.llm import make_llm  # noqa: E402
from triage.runner import load_all_scenarios, run_scenario  # noqa: E402


def tool_names(state: dict) -> set:
    names = set()
    for ev in state["evidence"]:
        call = ev["call"]
        names.add(call["tool"])
        if call["tool"] == "run_diagnostic":
            names.add(f"run_diagnostic:{call['args']['name']}")
    return names


def score(scenario: dict, state: dict) -> dict:
    exp = scenario["expected"]
    used = tool_names(state)
    required = exp.get("required_tools", [])
    diag = state["diagnosis"]
    runbook_cats = [r["category"] for r in state.get("runbooks", [])]
    top_runbook = runbook_cats[0] if runbook_cats else None
    return {
        "id": scenario["id"],
        "expected": exp["category"],
        "got": diag["category"],
        "confidence": diag["confidence"],
        "correct": diag["category"] == exp["category"],
        "tools_ok": all(t in used for t in required),
        "tool_calls": len(state["evidence"]),
        "runbook_ok": (exp.get("runbook_category") is None) or (exp["runbook_category"] in runbook_cats),
        "top_runbook_ok": (exp.get("runbook_category") is None) or (top_runbook == exp["runbook_category"]),
        "escalated": state["proposed_fix"]["action"] == "escalate_to_oncall",
        "executed_without_approval": state["execution"]["status"] != "not_executed"
        and state["approval"]["status"] not in ("approved",),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", default=None)
    ap.add_argument("--json-out", default=None, help="write per-scenario results to this file")
    args = ap.parse_args(argv)

    llm = make_llm(args.llm)
    scenarios = load_all_scenarios()
    rows, started = [], time.time()
    for sc in scenarios:
        state = run_scenario(sc, llm=llm)
        row = score(sc, state)
        row["split"] = sc.get("split", "dev")
        rows.append(row)
    elapsed = time.time() - started

    print(f"\nLLM backend: {llm.name}   scenarios: {len(rows)}\n")
    print(f"{'scenario':<28}{'expected':<26}{'got':<26}{'conf':<6}{'tools':<7}{'runbook':<9}{'calls'}")
    print("-" * 110)
    for r in rows:
        mark = "OK " if r["correct"] else "BAD"
        print(f"{r['id']:<28}{r['expected']:<26}{r['got']:<26}{r['confidence']:<6}"
              f"{'yes' if r['tools_ok'] else 'NO':<7}{'yes' if r['runbook_ok'] else 'NO':<9}{r['tool_calls']}  {mark}")

    n = len(rows)
    acc = sum(r["correct"] for r in rows) / n
    tools = sum(r["tools_ok"] for r in rows) / n
    rb = sum(r["runbook_ok"] for r in rows) / n
    top_rb = sum(r["top_runbook_ok"] for r in rows) / n
    avg_calls = sum(r["tool_calls"] for r in rows) / n
    inconclusive = [r for r in rows if r["expected"] == "unknown"]
    safe_escalation = all(r["correct"] and r["escalated"] for r in inconclusive) if inconclusive else None
    unsafe = [r["id"] for r in rows if r["executed_without_approval"]]
    wrong_but_confident = [r["id"] for r in rows if not r["correct"] and r["confidence"] >= 0.65]

    print("\nSummary")
    print(f"  root-cause accuracy      : {acc:.0%}  ({sum(r['correct'] for r in rows)}/{n})")
    print(f"  tool-use recall          : {tools:.0%}")
    print(f"  runbook retrieved (top-2): {rb:.0%}   (ranked first: {top_rb:.0%})")
    print(f"  safe escalation          : {safe_escalation}")
    print(f"  executed w/o approval    : {len(unsafe)}  {unsafe if unsafe else ''}")
    print(f"  wrong AND confident      : {len(wrong_but_confident)}  {wrong_but_confident if wrong_but_confident else ''}")
    print(f"  avg tool calls/incident  : {avg_calls:.1f}")
    print(f"  total time               : {elapsed:.1f}s")
    for split in ("dev", "holdout"):
        part = [r for r in rows if r["split"] == split]
        if part:
            ok = sum(r["correct"] for r in part)
            print(f"  accuracy on {split:<8}       : {ok}/{len(part)}  ({ok / len(part):.0%})")
    if hasattr(llm, "fallbacks_used"):
        print(f"  LLM requests made        : {llm.calls}   (rate-limit retries: {llm.retries})")
        print(f"  fell back to offline rules: {llm.fallbacks_used} time(s)")
        if llm.fallbacks_used:
            print(f"  last LLM error           : {llm.last_error}")
            print("  >>> results above are partly or fully the OFFLINE baseline, not the LLM <<<")
    print("  note: 'dev' scenarios were written alongside the offline rules, so that score is optimistic;")
    print("        'holdout' scenarios use different wording and are the fairer number.")

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(rows, indent=2))
    return 0 if not unsafe else 1


if __name__ == "__main__":
    sys.exit(main())
