"""Writes the trace files to docs/traces (milestone 1 part 5). Mock model, no API key.
Run: python -m src.make_traces
"""
from pathlib import Path

from src.agent import run_turn, save_trace
from src.state import AgentState
from src.tools import MenuStore, PreferenceStore, RecipeStore, Session

OUT = Path(__file__).resolve().parent.parent / "docs" / "traces"
MENUS = Path("output/menus")
QUESTION = "תפריט צמחוני ליום, 2000 קלוריות, אני אלרגי לבוטנים"


def one_run(name, fail_next=0, approve=None):
    recipes = RecipeStore(fail_next=fail_next)     # MOCK: fail_next simulates the store being down
    session = Session(user_id="demo_user", thread_id=name, recipes=recipes,
                      prefs=PreferenceStore(), menus=MenuStore(MENUS))
    trace = []
    state = run_turn(AgentState(thread_id=name, user_id="demo_user"), QUESTION, session,
                     approve=approve, trace=trace)
    trace.append({"step": state.step, "event": "END", "status": state.status,
                  "answer": state.messages[-1].content})
    save_trace(trace, OUT / f"{name}.jsonl")
    print(f"{name}: {state.status} after {state.step} steps -> {state.messages[-1].content}")
    return trace


if __name__ == "__main__":
    one_run("normal_run", approve=lambda text: True)                 # human says yes, menu is saved
    one_run("transient_failure_run", fail_next=2)                    # store fails twice, 3rd try works
    one_run("permanent_outage_run", fail_next=100)                   # store stays down: clear stop
