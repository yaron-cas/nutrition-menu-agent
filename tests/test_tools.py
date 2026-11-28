"""Tool tests (lesson 2): for every tool a valid input, an invalid input and a transient failure.
No internet and no API key. Failures are simulated with the MOCK settings of the stores.
Run: pytest
"""
import pytest

from src import tools
from src.tools import MenuStore, PreferenceStore, RecipeStore, Session, contracts, run_tool

DAY1 = {"day": 1, "items": [{"recipe_id": "R01"}, {"recipe_id": "R14"}, {"recipe_id": "R27"}]}


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch):
    monkeypatch.setattr(tools, "BACKOFF_SEC", 0.001)   # don't really wait in tests


@pytest.fixture
def s(tmp_path):
    return Session(user_id="user_a", thread_id="t1", recipes=RecipeStore(),
                   prefs=PreferenceStore(), menus=MenuStore(tmp_path))


# ---------- search_recipes

def test_search_valid_input(s):
    r = run_tool("search_recipes", {"query": "breakfast", "meal_type": "breakfast",
                                    "exclude_allergens": ["gluten", "eggs"]}, s)
    assert r["status"] == "ok"
    assert 1 <= len(r["data"]["results"]) <= 5
    for hit in r["data"]["results"]:
        assert hit["meal_type"] == "breakfast"
        assert not {"gluten", "eggs"} & set(hit["allergens"])


def test_search_invalid_input(s):
    r = run_tool("search_recipes", {"query": "", "top_k": 99}, s)
    assert r["error"]["type"] == "invalid_input"
    assert s.recipes.calls == 0                # rejected before the store was called


def test_search_transient_failure(s):
    s.recipes.fail_next = 2                    # 2 fails, then ok
    r = run_tool("search_recipes", {"query": "soup"}, s)
    assert r["status"] == "ok"
    assert s.recipes.calls == 3


def test_search_empty_result_is_not_an_error(s):
    r = run_tool("search_recipes", {"query": "sushi pizza"}, s)
    assert r["status"] == "ok" and r["data"]["results"] == []


# ---------- calculate_nutrition

def test_nutrition_valid_input(s):
    r = run_tool("calculate_nutrition", {"items": [{"recipe_id": "R01"},
                                                   {"recipe_id": "R14", "servings": 2}]}, s)
    assert r["status"] == "ok"
    assert r["data"]["total_calories"] == 350 + 2 * 480
    assert [x["recipe_id"] for x in r["data"]["lines"]] == ["R01", "R14"]


def test_nutrition_invalid_input(s):
    r = run_tool("calculate_nutrition", {"items": [{"recipe_id": "R01", "servings": 10}]}, s)
    assert r["error"]["type"] == "invalid_input"


def test_nutrition_unknown_recipe_is_permanent(s):
    r = run_tool("calculate_nutrition", {"items": [{"recipe_id": "R99"}]}, s)
    assert r["error"]["type"] == "not_found"
    assert r["error"]["retryable"] is False
    assert s.recipes.calls == 1                # no retry for a permanent error


def test_nutrition_transient_failure_retries_exhausted(s):
    s.recipes.fail_next = 10                   # the store is down the whole time
    r = run_tool("calculate_nutrition", {"items": [{"recipe_id": "R01"}]}, s)
    assert r["error"]["type"] == "service_unavailable"
    assert r["error"]["retryable"] is True
    assert s.recipes.calls == 3


# ---------- build_shopping_list

def test_shopping_valid_input(s):
    r = run_tool("build_shopping_list", {"days": [{"day": 1, "items": [
        {"recipe_id": "R01"}, {"recipe_id": "R09", "servings": 2}]}]}, s)
    items = {(i["name"], i["unit"]): i["qty"] for i in r["data"]["items"]}
    assert items[("banana", "unit")] == 3      # 1 in R01 + 1 in R09 x 2 servings
    assert items[("oats", "g")] == 100         # 60 + 20 x 2


def test_shopping_invalid_input(s):
    r = run_tool("build_shopping_list", {"days": []}, s)
    assert r["error"]["type"] == "invalid_input"


def test_shopping_timeout(s):
    s.recipes.delay = 10                       # the "service" is slower than the time limit
    s.timeout = 1
    r = run_tool("build_shopping_list", {"days": [DAY1]}, s)
    assert r["error"]["type"] == "service_unavailable"
    assert "timeout" in r["error"]["message"]


# ---------- save_preferences

def test_prefs_valid_input(s):
    r = run_tool("save_preferences", {"target_calories": 2000, "tags": ["vegetarian"]}, s)
    assert r["status"] == "ok"
    assert s.prefs.get("user_a")["target_calories"] == 2000


def test_prefs_invalid_input_user_id_from_model(s):
    # the model tries to write into someone else's memory
    r = run_tool("save_preferences", {"target_calories": 2000, "user_id": "user_b"}, s)
    assert r["error"]["type"] == "invalid_input"
    assert s.prefs.get("user_b") is None


def test_prefs_invalid_input_out_of_range(s):
    r = run_tool("save_preferences", {"target_calories": 800}, s)
    assert r["error"]["type"] == "invalid_input"


def test_prefs_transient_failure(s):
    s.prefs.fail_next = 1
    r = run_tool("save_preferences", {"target_calories": 1800}, s)
    assert r["status"] == "ok"
    assert s.log[-1]["attempts"] == 2


# ---------- save_menu

def test_menu_without_approval_is_denied(s):
    r = run_tool("save_menu", {"target_calories": 2000, "days": [DAY1]}, s)
    assert r["error"]["type"] == "permission_denied"
    assert s.menus.writes == 0


def test_menu_valid_input_after_approval_no_double_save(s):
    s.approved = True
    first = run_tool("save_menu", {"target_calories": 2000, "days": [DAY1]}, s)
    second = run_tool("save_menu", {"target_calories": 2000, "days": [DAY1]}, s)
    assert first["status"] == "ok" and not first["data"]["duplicate"]
    assert second["data"]["duplicate"] and second["data"]["path"] == first["data"]["path"]
    assert s.menus.writes == 1


def test_menu_invalid_input(s):
    s.approved = True
    r = run_tool("save_menu", {"target_calories": 2000, "days": [{"day": 9, "items": [{"recipe_id": "R01"}]}]}, s)
    assert r["error"]["type"] == "invalid_input"


def test_menu_transient_failure(s):
    s.approved = True
    s.menus.fail_next = 1
    r = run_tool("save_menu", {"target_calories": 2000, "days": [DAY1]}, s)
    assert r["status"] == "ok"
    assert s.menus.writes == 1


# ---------- general

def test_unknown_tool_is_rejected(s):
    r = run_tool("delete_all_menus", {}, s)
    assert r["error"]["type"] == "permission_denied"


def test_every_tool_has_a_contract():
    c = {x["name"]: x for x in contracts()}
    assert set(c) == {"search_recipes", "calculate_nutrition", "build_shopping_list",
                      "save_preferences", "save_menu"}
    for x in c.values():
        assert x["description"] and x["input_schema"]["properties"] and x["output_schema"]["properties"]
    assert c["save_menu"]["needs_approval"] is True


def test_every_decision_is_logged(s):
    run_tool("save_menu", {"target_calories": 2000, "days": [DAY1]}, s)
    run_tool("search_recipes", {"query": "soup"}, s)
    assert [(x["tool"], x["decision"], x["status"]) for x in s.log] == [
        ("save_menu", "rejected", "error"), ("search_recipes", "executed", "ok")]
