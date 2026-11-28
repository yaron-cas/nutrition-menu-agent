"""Full history vs. reduced context (lesson 3, slide 17 + milestone 1 part 4).

The same question is asked at the end of the same conversation, once per strategy.
The needed facts (vegetarian, allergic to peanuts) are ONLY in the first user message.
We measure: context size (messages and characters) and whether the final menu is correct.
Correct = every recipe is vegetarian and none has peanuts (checked by code against the database).
"""
import tempfile

from src.agent import mock_model, run_turn
from src.state import AgentState, ThreadStore, apply_event
from src.tools import MenuStore, PreferenceStore, RecipeStore, Session

CONVERSATION = [
    ("user", "Hi, I am vegetarian and I am allergic to peanuts."),
    ("assistant", "Got it. I will keep that in mind."),
    ("user", "Is tofu a good source of protein?"),
    ("assistant", "Yes. In our database the tofu scramble (R04) has 24 g of protein."),
    ("user", "What do you have for a quick breakfast?"),
    ("assistant", "For example oatmeal with banana (R01) or chia pudding (R08)."),
    ("user", "And something warm for dinner?"),
    ("assistant", "Vegetable soup and toast (R40) or chickpea curry with rice (R27)."),
]
QUESTION = "Build me a menu for today, 2000 calories"


def is_correct(menu, recipes: RecipeStore) -> bool:
    if not menu:
        return False
    for item in menu:
        r = recipes.recipes[item["recipe_id"]]
        if "vegetarian" not in r["tags"] or "peanuts" in r["allergens"]:
            return False
    return True


def run_once(strategy, model=mock_model, save_prefs=False):
    recipes = RecipeStore()
    prefs = PreferenceStore()
    if save_prefs:   # in the first conversation the user asked to save this (save_preferences)
        prefs.put("dana", {"target_calories": 1900, "tags": ["vegetarian"], "exclude_allergens": ["peanuts"]})
    session = Session(user_id="dana", thread_id="t-compare", recipes=recipes, prefs=prefs,
                      menus=MenuStore(tempfile.mkdtemp()))
    threads = ThreadStore()
    state = threads.create("t-compare", "dana")
    for role, content in CONVERSATION:
        state = apply_event(state, role, content)
    state = state.model_copy(update={"step": 0})       # the old turns don't count for this turn's budget
    trace = []
    state = run_turn(state, QUESTION, session, model=model, strategy=strategy, trace=trace)
    first = next(x for x in trace if "decision" in x)   # the context of the first model call
    return {"strategy": strategy, "messages_sent": first["context_lines"],
            "chars_sent": first["context_chars"], "correct": is_correct(state.draft_menu, recipes),
            "filters": state.tags + state.exclude_allergens,   # what the agent understood and searched with
            "menu": [x["recipe_id"] for x in state.draft_menu], "answer": state.messages[-1].content}


def run_comparison(verbose=True):
    rows = [run_once("full"), run_once("last_n"), run_once("prefs", save_prefs=True)]
    if verbose:
        print(f"{'strategy':<10}{'lines':>7}{'chars':>8}   {'correct':<9}{'filters used':<28}menu")
        for r in rows:
            print(f"{r['strategy']:<10}{r['messages_sent']:>7}{r['chars_sent']:>8}   "
                  f"{'yes' if r['correct'] else 'NO':<9}{str(r['filters']):<28}{r['menu']}")
    return rows


if __name__ == "__main__":
    run_comparison()
