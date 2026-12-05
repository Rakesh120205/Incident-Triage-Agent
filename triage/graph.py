"""Workflow graph.

    ingest -> triage -> plan -> investigate -> retrieve_runbooks -> diagnose
                          ^                                            |
                          +---- (confidence low, steps left) ----------+
                                                                       v
                         propose_fix -> approval_gate -> execute(dry run) -> report

Uses LangGraph when it is installed (pip install langgraph); otherwise a tiny built-in
runner with the same add_node / add_edge / add_conditional_edges API runs the same nodes.
Set TRIAGE_ENGINE=mini to force the built-in runner.
"""
from __future__ import annotations

import os

from .environment import Environment
from .nodes import make_nodes, route_after_approval, route_after_diagnose, route_after_plan
from .state import IncidentState

START, END = "__start__", "__end__"


class MiniGraph:
    """Minimal stand-in for langgraph.StateGraph (nodes, edges, conditional edges, invoke)."""

    engine = "mini"

    def __init__(self, _schema=None):
        self.nodes, self.edges, self.conditional = {}, {}, {}

    def add_node(self, name, fn):
        self.nodes[name] = fn

    def add_edge(self, source, target):
        self.edges[source] = target

    def add_conditional_edges(self, source, router, mapping=None):
        self.conditional[source] = (router, mapping or {})

    def compile(self):
        if START not in self.edges:
            raise ValueError("graph has no entry edge")
        return self

    def invoke(self, state, recursion_limit: int = 60):
        state = dict(state)
        current = self.edges[START]
        for _ in range(recursion_limit):
            if current == END:
                return state
            state.update(self.nodes[current](state) or {})
            if current in self.conditional:
                router, mapping = self.conditional[current]
                key = router(state)
                current = mapping.get(key, key)
            else:
                current = self.edges[current]
        raise RuntimeError("graph exceeded recursion limit")


def _graph_backend():
    if os.environ.get("TRIAGE_ENGINE", "").lower() != "mini":
        try:
            from langgraph.graph import END as LG_END
            from langgraph.graph import START as LG_START
            from langgraph.graph import StateGraph

            return StateGraph, LG_START, LG_END, "langgraph"
        except ImportError:
            pass
    return MiniGraph, START, END, "mini"


class TriageAgent:
    def __init__(self, compiled, engine: str):
        self._compiled = compiled
        self.engine = engine

    def run(self, state: IncidentState) -> dict:
        return dict(self._compiled.invoke(state))


def build_agent(llm, env: Environment, approval_fn, retriever=None) -> TriageAgent:
    graph_cls, start, end, engine = _graph_backend()
    nodes = make_nodes(llm, env, approval_fn, retriever)

    graph = graph_cls(IncidentState)
    for name, fn in nodes.items():
        graph.add_node(name, fn)

    graph.add_edge(start, "ingest")
    graph.add_edge("ingest", "triage")
    graph.add_edge("triage", "plan")
    graph.add_conditional_edges("plan", route_after_plan, {"investigate": "investigate", "propose_fix": "propose_fix"})
    graph.add_edge("investigate", "retrieve_runbooks")
    graph.add_edge("retrieve_runbooks", "diagnose")
    graph.add_conditional_edges("diagnose", route_after_diagnose, {"plan": "plan", "propose_fix": "propose_fix"})
    graph.add_edge("propose_fix", "approval_gate")
    graph.add_conditional_edges("approval_gate", route_after_approval, {"execute": "execute", "report": "report"})
    graph.add_edge("execute", "report")
    graph.add_edge("report", end)
    return TriageAgent(graph.compile(), engine)
