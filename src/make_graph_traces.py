"""Milestone 2: writes a trace file for every path, the checkpointer demo, and the graph diagram.
Mock model, no API key. Run: python -m src.make_graph_traces

Every line of a trace is one node that ran (from graph.stream(stream_mode="updates")):
the node, the event it decided, and which state fields it changed.
"""
import json
from pathlib import Path

from langgraph.types import Command

from src.graph import build_graph, config, new_input, run_stream
from src.tools import MenuStore, RecipeStore

DOCS = Path(__file__).resolve().parent.parent / "docs"
OUT = DOCS / "traces" / "milestone2"


def save(name, lines):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n",
                                       encoding="utf-8")


def end_line(graph, cfg):
    snap = graph.get_state(cfg)
    s = snap.values
    return {"END": s["status"] or "PAUSED", "next": list(snap.next), "step": s["step"],
            "max_steps": s["max_steps"], "answer": s["answer"]}


def run(name, phases, recipes=None, max_steps=15, thread=None):
    """phases: the first user message, then resume values (each one continues the same thread)."""
    graph = build_graph(recipes=recipes or RecipeStore(), menus=MenuStore("output/menus"))
    cfg = config(thread or name)
    lines = []
    for i, value in enumerate(phases):
        inp = new_input(value, max_steps=max_steps) if i == 0 else Command(resume=value)
        lines.append({"phase": "start" if i == 0 else "resume", "thread_id": cfg["configurable"]["thread_id"],
                      "input": value})
        lines += run_stream(graph, inp, cfg)
    lines.append(end_line(graph, cfg))
    save(name, lines)
    print(f"{name}: {lines[-1]['END']} after {lines[-1]['step']} steps -> {lines[-1]['answer']}")
    return graph


def checkpointer_demo():
    """Two separate conversations on the same graph and checkpointer, and one run that stops and resumes."""
    graph = build_graph(menus=MenuStore("output/menus"))
    a, b = config("thread-a", "user_a"), config("thread-b", "user_b")
    lines = [{"phase": "start", "thread_id": "thread-a", "input": "תבנה לי תפריט בריא"}]
    lines += run_stream(graph, new_input("תבנה לי תפריט בריא"), a)
    lines.append({"get_state": "thread-a", "next": list(graph.get_state(a).next),
                  "target_calories": graph.get_state(a).values["target_calories"]})
    lines.append({"phase": "start", "thread_id": "thread-b", "input": "vegan menu for today, 2200 calories"})
    lines += run_stream(graph, new_input("vegan menu for today, 2200 calories"), b)
    lines.append({"phase": "resume", "thread_id": "thread-a", "input": "1800 calories"})
    lines += run_stream(graph, Command(resume="1800 calories"), a)
    for cfg in (a, b):
        s = graph.get_state(cfg).values
        lines.append({"get_state": cfg["configurable"]["thread_id"], "next": list(graph.get_state(cfg).next),
                      "target_calories": s["target_calories"], "tags": s["tags"],
                      "user_messages": [m["content"] for m in s["messages"] if m["role"] == "user"]})
    lines.append({"checkpoints_in_thread_a": len(list(graph.get_state_history(a)))})
    save("checkpointer_demo", lines)
    print("checkpointer_demo: thread-a and thread-b kept separate states")


def diagram():
    graph = build_graph()
    (DOCS / "graph.mmd").write_text(graph.get_graph().draw_mermaid(), encoding="utf-8")
    print("diagram: docs/graph.mmd")


if __name__ == "__main__":
    run("success", ["vegetarian menu for today, 2000 calories, remember my preferences", True])
    run("missing_info", ["תבנה לי תפריט בריא", "2000 קלוריות", True])
    run("transient_failure", ["menu for today, 2000 calories", True], recipes=RecipeStore(fail_next=2))
    run("transient_failure_controlled_end", ["menu for today, 2000 calories"], recipes=RecipeStore(fail_next=100))
    run("budget_exhausted", ["menu for today, 2000 calories"], recipes=RecipeStore(fail_next=100), max_steps=2)
    checkpointer_demo()
    diagram()
