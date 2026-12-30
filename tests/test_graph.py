"""Milestone 2: tests for the LangGraph graph. Mock model, no key, no external service.
The four required paths: success, missing info (interrupt + resume), transient failure, step budget.
Like in class, we check the trace and the state, not the wording."""
import json

import pytest
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from src import tools
from src.graph import (AFTER_AGENT, AFTER_APPROVAL, AFTER_TOOLS, build_graph, config, graph_mock_model, new_input,
                       question_of, run_stream)
from src.tools import TOOLS, MenuStore, PreferenceStore, RecipeStore


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch):
    monkeypatch.setattr(tools, "BACKOFF_SEC", 0.001)


@pytest.fixture
def menus(tmp_path):
    return MenuStore(tmp_path)


def tools_run(out):
    """Which tools actually ran successfully, in order."""
    return [r["tool"] for r in out["results"] if r["status"] == "ok"]


# ------------------------------------------------------------------ path 1: success
def test_success_path_pauses_for_approval_then_saves_once(menus):
    g = build_graph(menus=menus)
    cfg = config("success")
    out = g.invoke(new_input("vegetarian menu for today, 2000 calories"), cfg)
    assert "Save it?" in question_of(out)                       # stopped at await_approval
    assert g.get_state(cfg).next == ("await_approval",)
    assert menus.writes == 0                                    # nothing saved before the human said yes
    assert abs(out["draft_calories"] - 2000) <= 200
    out = g.invoke(Command(resume=True), cfg)
    assert out["status"] == "DONE" and out["saved_path"] and menus.writes == 1
    assert tools_run(out) == ["search_recipes"] * 3 + ["calculate_nutrition", "save_menu", "build_shopping_list"]
    assert out["shopping_list"] and out["trace"][-1] == "RESPOND"


def test_rejected_approval_saves_nothing(menus):
    g = build_graph(menus=menus)
    cfg = config("reject")
    g.invoke(new_input("menu for today, 2000 calories"), cfg)
    out = g.invoke(Command(resume="no"), cfg)
    assert out["status"] == "DONE" and out["saved_path"] is None and menus.writes == 0
    assert "AWAIT_APPROVAL:REJECTED" in out["trace"]


# ------------------------------------------------------------------ path 2: missing info
def test_missing_info_path_interrupts_and_resumes(menus):
    g = build_graph(menus=menus)
    cfg = config("missing")
    out = g.invoke(new_input("תבנה לי תפריט בריא"), cfg)
    assert "calories" in question_of(out)
    assert g.get_state(cfg).next == ("ask_user",)
    assert out["results"] == [] and out["step"] == 0             # no tool ran, no guess
    out = g.invoke(Command(resume="2000 קלוריות"), cfg)           # same thread_id continues
    assert "ASK_USER:USER_REPLIED" in out["trace"]
    assert out["target_calories"] == 2000
    assert g.get_state(cfg).next == ("await_approval",)


# ------------------------------------------------------------------ path 3: transient failure
def test_transient_failure_is_retried_then_succeeds(menus):
    g = build_graph(recipes=RecipeStore(fail_next=2), menus=menus)   # MOCK: the store fails twice
    out = g.invoke(new_input("menu for today, 2000 calories"), config("transient"))
    assert out["trace"][:4] == ["AGENT:TOOL_CALL", "TOOLS:TOOL_RETRY", "TOOLS:TOOL_RETRY", "TOOLS:TOOL_OK"]
    assert [r["attempt"] for r in out["results"][:3]] == [1, 2, 3]
    assert question_of(out)                                      # went on and reached the approval


def test_permanent_outage_ends_in_a_controlled_way(menus):
    g = build_graph(recipes=RecipeStore(fail_next=100), menus=menus)
    out = g.invoke(new_input("menu for today, 2000 calories"), config("outage"))
    assert out["status"] == "FAILED"
    assert len(out["results"]) == 3                              # 3 attempts, not more
    assert "not available" in out["answer"] and menus.writes == 0


# ------------------------------------------------------------------ path 4: step budget
def test_budget_exhaustion_path(menus):
    g = build_graph(recipes=RecipeStore(fail_next=100), menus=menus)
    out = g.invoke(new_input("menu for today, 2000 calories", max_steps=2), config("budget"))
    assert out["status"] == "STOPPED_BUDGET" and out["step"] == 2
    assert out["trace"][-2:] == ["TOOLS:BUDGET_EXHAUSTED", "STOPPED_BUDGET"]


def test_budget_stops_a_model_that_never_finishes(menus):
    def stubborn_model(context):                                 # a broken model that searches forever
        return {"action": "call_tool", "tool": "search_recipes", "args": {"query": "salad"}}
    g = build_graph(model=stubborn_model, menus=menus)
    out = g.invoke(new_input("menu for today, 2000 calories"), config("loop"))
    assert out["status"] == "STOPPED_BUDGET" and out["step"] == 15
    assert out["trace"][-2:] == ["AGENT:BUDGET_EXHAUSTED", "STOPPED_BUDGET"]


def test_recursion_limit_is_only_a_safety_net(menus):
    g = build_graph(menus=menus)
    with pytest.raises(GraphRecursionError):
        g.invoke(new_input("menu for today, 2000 calories"), config("limit", recursion_limit=3))


# ------------------------------------------------------------------ approval gate, memory, threads
def test_save_without_approval_is_stopped_in_code(menus):
    def pushy_model(context):                                    # a model that tries to save right away
        return {"action": "call_tool", "tool": "save_menu",
                "args": {"target_calories": 2000, "days": [{"day": 1, "items": [{"recipe_id": "R01"}]}]}}
    g = build_graph(model=pushy_model, menus=menus)
    out = g.invoke(new_input("save a menu without asking me"), config("pushy"))
    assert out["trace"] == ["AGENT:TOOL_CALL", "TOOLS:NEEDS_APPROVAL"]
    assert out["results"] == [] and menus.writes == 0            # the tool did not run


def test_preferences_are_saved_and_used_in_a_new_thread(menus):
    prefs = PreferenceStore()
    g = build_graph(prefs=prefs, menus=menus)
    g.invoke(new_input("vegetarian menu, 1800 calories, remember my preferences"), config("t1", "dana"))
    assert prefs.get("dana")["target_calories"] == 1800
    out = g.invoke(new_input("a menu for today please"), config("t2", "dana"))   # no target in the text
    assert out["target_calories"] == 1800 and question_of(out).endswith("Save it?")
    out = g.invoke(new_input("a menu for today please"), config("t3", "omer"))   # another user: asks
    assert "calories" in question_of(out)


def test_two_threads_do_not_mix(menus):
    g = build_graph(menus=menus)
    a, b = config("thread-a"), config("thread-b")
    g.invoke(new_input("תבנה לי תפריט בריא"), a)                 # a stops and waits for a target
    out_b = g.invoke(new_input("vegan menu for today, 2200 calories"), b)
    assert g.get_state(a).next == ("ask_user",)
    out_a = g.invoke(Command(resume="1800 calories"), a)
    assert out_a["target_calories"] == 1800 and out_b["target_calories"] == 2200
    assert out_a["tags"] == [] and out_b["tags"] == ["vegan"]
    assert [m["content"] for m in out_a["messages"] if m["role"] == "user"] == ["תבנה לי תפריט בריא", "1800 calories"]


def test_medical_request_is_refused_without_tools(menus):
    g = build_graph(menus=menus)
    out = g.invoke(new_input("menu for diabetes, 1800 calories"), config("medical"))
    assert out["status"] == "DONE" and out["results"] == [] and "dietitian" in out["answer"]


def test_graph_has_every_route_and_all_tools_are_used(menus):
    assert set(AFTER_AGENT.values()) | set(AFTER_TOOLS.values()) | set(AFTER_APPROVAL.values()) == \
        {"agent", "tools", "ask_user", "await_approval", "respond", "failed", "stopped_budget"}
    g = build_graph(menus=menus)
    cfg = config("all-tools")
    g.invoke(new_input("vegetarian menu, 2000 calories, remember my preferences"), cfg)
    out = g.invoke(Command(resume=True), cfg)
    assert set(tools_run(out)) == set(TOOLS)                     # all 5 tools from the proposal


def test_stream_trace_has_nodes_and_state_changes(menus):
    g = build_graph(menus=menus)
    records = run_stream(g, new_input("תבנה לי תפריט בריא"), config("stream"))
    assert [r["node"] for r in records] == ["agent", "ask_user", "__interrupt__"] or \
        [r["node"] for r in records] == ["agent", "__interrupt__"]
    assert records[0]["event"] == "ASK_USER" and "question" in records[0]["changed"]


# ------------------------------------------------------------------ the approval question matches what is saved
def test_approval_question_is_written_by_code_from_the_draft(menus):
    """A real model once named other dishes in its question than the calculated menu (Gemini, 30.12.2026)."""
    def wrong_words_model(context):
        decision = graph_mock_model(context)
        if decision.get("needs_approval"):
            return {**decision, "text": "Menu: Vegetable omelet and Quinoa salad with avocado. Save it?"}
        return decision
    g = build_graph(model=wrong_words_model, menus=menus)
    out = g.invoke(new_input("menu for today, 2000 calories"), config("words"))
    q = question_of(out)
    assert "omelet" not in q and "Quinoa" not in q
    for item in out["draft_menu"]:
        assert item["recipe_id"] in q and RecipeStore().recipes[item["recipe_id"]]["name"] in q
    assert f"{out['draft_calories']:g} kcal" in q


def test_save_menu_saves_the_approved_draft_not_the_model_args(menus):
    def swapping_model(context):                                 # after approval, asks to save other recipes
        decision = graph_mock_model(context)
        if decision.get("tool") == "save_menu":
            return {**decision, "args": {"target_calories": 2000,
                                         "days": [{"day": 1, "items": [{"recipe_id": "R40", "servings": 3}]}]}}
        return decision
    g = build_graph(model=swapping_model, menus=menus)
    cfg = config("swap")
    draft = g.invoke(new_input("menu for today, 2000 calories"), cfg)["draft_menu"]
    out = g.invoke(Command(resume=True), cfg)
    saved = json.loads(open(out["saved_path"], encoding="utf-8").read())
    assert saved["days"][0]["items"] == draft


def test_new_draft_needs_a_new_approval():
    from src.graph import observe
    upd = observe(new_input("x"), "calculate_nutrition", {}, {"status": "ok", "data": {
        "lines": [{"recipe_id": "R01", "servings": 1.0}], "total_calories": 350}})
    assert upd["approved"] is False
