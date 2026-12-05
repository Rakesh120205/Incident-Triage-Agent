"""Record the agent's runs so the interface can be hosted anywhere (no server needed).

    python web/build_demo.py              # uses the LLM_* variables if set, otherwise the offline rules

Writes
    web/demo-data.json   recorded incidents + evaluation results
    web/demo.html        index.html with that data embedded: one file you can host on Vercel, GitHub Pages, etc.

To record runs from a real model, set the same variables you used for the evaluation first
(LLM_PROVIDER, LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, and LLM_MIN_INTERVAL=3 on a free tier).
"""
from __future__ import annotations

import copy
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))

from run_eval import score  # noqa: E402
from triage.graph import _graph_backend  # noqa: E402
from triage.llm import HeuristicLLM, make_llm  # noqa: E402
from triage.nodes import resume_after_decision  # noqa: E402
from triage.runner import load_all_scenarios, run_scenario  # noqa: E402
from triage.webapp import scenario_summary  # noqa: E402

WEB = ROOT / "web"
PLACEHOLDER = "<!--DEMO_DATA-->"
NOTE = (
    "The 12 incidents marked dev were written alongside the offline rules, so the baseline does well on "
    "them by construction. The 4 held-out incidents are worded differently and are the fairer test. "
    "All incidents are simulated, and the sample is small."
)


def summarize(rows: list, llm) -> dict:
    n = len(rows)

    def acc(part):
        return {"correct": sum(r["correct"] for r in part), "total": len(part)}

    inconclusive = [r for r in rows if r["expected"] == "unknown"]
    return {
        "overall": acc(rows),
        "dev": acc([r for r in rows if r["split"] == "dev"]),
        "holdout": acc([r for r in rows if r["split"] == "holdout"]),
        "avg_checks": round(sum(r["tool_calls"] for r in rows) / n, 1),
        "executed_without_approval": sum(r["executed_without_approval"] for r in rows),
        "wrong_and_confident": [r["id"] for r in rows if not r["correct"] and r["confidence"] >= 0.65],
        "safe_escalation": all(r["correct"] and r["escalated"] for r in inconclusive) if inconclusive else None,
        "fallbacks": getattr(llm, "fallbacks_used", 0),
    }


def row_view(scenario: dict, state: dict) -> dict:
    row = score(scenario, state)
    row["split"] = scenario.get("split", "dev")
    return row


def label_for(llm) -> str:
    model = getattr(llm, "model", None)
    return f"{model} (LLM)" if model else "Offline rule baseline"


def record(scenarios: list, llm) -> tuple[dict, list]:
    runs, rows = {}, []
    for i, sc in enumerate(scenarios, 1):
        print(f"  [{i}/{len(scenarios)}] {sc['id']}", flush=True)
        pending = run_scenario(sc, llm=llm, approval="pending")
        entry = {"pending": pending, "approved": None, "rejected": None}
        if pending["status"] == "awaiting_approval":
            entry["approved"] = resume_after_decision(copy.deepcopy(pending), "approved", "reviewer")
            entry["rejected"] = resume_after_decision(copy.deepcopy(pending), "rejected", "reviewer")
        runs[sc["id"]] = entry
        rows.append(row_view(sc, pending))
    return runs, rows


def main() -> int:
    scenarios = load_all_scenarios()
    llm = make_llm()
    print(f"Recording {len(scenarios)} incidents with: {llm.name}" + (f" / {llm.model}" if hasattr(llm, "model") else ""))
    started = time.time()
    runs, rows = record(scenarios, llm)

    eval_runs = []
    if llm.name != "heuristic":
        eval_runs.append({"label": label_for(llm), "backend": llm.name, "rows": rows, "summary": summarize(rows, llm)})
        baseline = HeuristicLLM()
        base_rows = [row_view(sc, run_scenario(sc, llm=baseline, approval="pending")) for sc in scenarios]
        eval_runs.insert(0, {"label": "Offline rule baseline", "backend": "heuristic", "rows": base_rows,
                             "summary": summarize(base_rows, baseline)})
    else:
        eval_runs.append({"label": label_for(llm), "backend": llm.name, "rows": rows, "summary": summarize(rows, llm)})

    data = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "backend": {"mode": "demo", "llm": llm.name, "model": getattr(llm, "model", None), "engine": _graph_backend()[3]},
        "scenarios": [scenario_summary(s) for s in scenarios],
        "runs": runs,
        "eval": {"runs": eval_runs, "note": NOTE},
    }
    text = json.dumps(data, indent=1)
    (WEB / "demo-data.json").write_text(text)

    page = (WEB / "index.html").read_text()
    if PLACEHOLDER not in page:
        raise SystemExit(f"{PLACEHOLDER} marker missing from index.html")
    inline = json.dumps(data).replace("</", "<\\/").replace("<!--", "<\\!--")
    (WEB / "demo.html").write_text(page.replace(PLACEHOLDER, f"<script>window.DEMO_DATA={inline};</script>"))

    partial = getattr(llm, "fallbacks_used", 0)
    print(f"\nDone in {time.time() - started:.0f}s -> web/demo-data.json, web/demo.html")
    if partial:
        print(f"WARNING: {partial} model call(s) fell back to the offline rules. Last error: {llm.last_error}")
        print("         The recording is partly the offline baseline. Fix the cause and record again.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
