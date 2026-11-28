"""The agent loop: Reason -> Act -> Observe, until a stop condition (lessons 1-2).

Who decides what:
  - the MODEL decides the next action (ask the user / call a tool / give the final answer),
    based only on the context that build_context() gives it.
  - our CODE validates and runs the tool (run_tool), updates the state, enforces the step budget,
    and asks the HUMAN before saving.

Stop conditions: final answer, question to the user, waiting for approval,
step budget (MAX_STEPS), or a tool that keeps failing.

By default the model is mock_model: a fixed, rule-based "model" with no API key (MOCK).
"""
import itertools
import json
import re
import time
from pathlib import Path

from src.state import MAX_STEPS, AgentState, apply_event, build_context
from src.tools import run_tool

MEALS = ["breakfast", "lunch", "dinner"]

TAG_WORDS = {"vegan": ["טבעוני", "vegan"],
             "vegetarian": ["צמחוני", "vegetarian"],
             "gluten_free": ["בלי גלוטן", "ללא גלוטן", "gluten free", "gluten-free"]}
ALLERGEN_WORDS = {"peanuts": ["בוטנים", "peanut"], "nuts": ["אגוזים", "nuts"],
                  "dairy": ["חלב", "לקטוז", "dairy", "lactose"], "eggs": ["ביצים", "eggs"],
                  "soy": ["סויה", "soy"], "fish": ["דגים", "fish"], "sesame": ["שומשום", "sesame"],
                  "gluten": ["גלוטן", "gluten"]}
ALLERGY_HINTS = ["אלרג", "רגיש", "בלי", "ללא", "allerg", "without", "no "]
MEDICAL_WORDS = ["סוכרת", "כליות", "הריון", "diabetes", "kidney", "pregnan"]


# ------------------------------------------------------------------ the mock model (MOCK)

def _has(text, word):
    """Whole-word match, so 'nuts' is not found inside 'peanuts'."""
    return re.search(r"(?<![a-z])" + re.escape(word) + r"s?(?![a-z])", text) is not None


def _read_request(context):
    """What the user asked for, read ONLY from the context lines (like a real model would)."""
    req = {"target_calories": None, "tags": [], "exclude_allergens": [], "medical": False}
    for line in context:
        # order: saved preferences, then what was already understood in this task, then the user's words
        if line.startswith("[saved preferences] "):
            saved = json.loads(line[len("[saved preferences] "):])
            req["target_calories"] = saved.get("target_calories")
            req["tags"] = list(saved.get("tags", []))
            req["exclude_allergens"] = list(saved.get("exclude_allergens", []))
    work = json.loads(context[-1][len("[work] "):])
    if work["target_calories"]:
        req["target_calories"] = work["target_calories"]
    req["tags"] = sorted(set(req["tags"]) | set(work["tags"]))
    req["exclude_allergens"] = sorted(set(req["exclude_allergens"]) | set(work["exclude_allergens"]))
    for line in context:
        if not line.startswith("user: "):
            continue
        text = line[6:].lower()
        for n in re.findall(r"\d[\d,]{2,5}", text):
            req["target_calories"] = int(n.replace(",", ""))
        for tag, words in TAG_WORDS.items():
            if any(_has(text, w) for w in words) and tag not in req["tags"]:
                req["tags"].append(tag)
        if any(h in text for h in ALLERGY_HINTS):
            for alg, words in ALLERGEN_WORDS.items():
                if any(_has(text, w) for w in words) and alg not in req["exclude_allergens"]:
                    req["exclude_allergens"].append(alg)
        if any(w in text for w in MEDICAL_WORDS):
            req["medical"] = True
    return req


def _best_combo(found, target):
    """Choose one recipe per meal (+ servings) with total calories closest to the target."""
    options = []
    for meal in MEALS:
        options.append([(r["recipe_id"], r["calories"], sv) for r in found[meal] for sv in (1, 1.5, 2)])
    best, best_score = None, None
    for combo in itertools.product(*options):
        total = sum(cal * sv for _, cal, sv in combo)
        score = abs(total - target) + 30 * sum(sv != 1 for _, _, sv in combo)   # prefer 1 serving
        if best_score is None or score < best_score:
            best, best_score = combo, score
    return [{"recipe_id": rid, "servings": sv} for rid, _, sv in best]


def mock_model(context):
    """Returns ONE decision: {"action": "ask_user" | "call_tool" | "final", ...}"""
    work = json.loads(context[-1][len("[work] "):])
    req = _read_request(context)

    if req["medical"]:
        return {"action": "final", "text": "I can't build a menu for a medical condition. "
                                           "Please talk to a dietitian or a doctor."}
    target = req["target_calories"]
    if target is None or not 1200 <= target <= 4000:
        return {"action": "ask_user", "question": "How many calories a day? (between 1,200 and 4,000)"}
    request = {k: req[k] for k in ("target_calories", "tags", "exclude_allergens")}

    if work["last_error"]:
        return {"action": "final", "request": request,
                "text": "The recipe database is not available right now. Nothing was saved. Try again later."}

    for meal in MEALS:
        if meal not in work["found"]:
            query = " ".join([meal, *req["tags"]])
            return {"action": "call_tool", "request": request, "tool": "search_recipes",
                    "args": {"query": query, "meal_type": meal, "tags": req["tags"],
                             "exclude_allergens": req["exclude_allergens"]}}

    if any(not work["found"][m] for m in MEALS):
        missing = [m for m in MEALS if not work["found"][m]]
        return {"action": "final", "request": request,
                "text": f"No recipe in the database fits your preferences for: {', '.join(missing)}."}

    if not work["draft_menu"]:
        items = _best_combo(work["found"], target)
        return {"action": "call_tool", "request": request, "tool": "calculate_nutrition",
                "args": {"items": items}}

    if work["saved_path"]:
        return {"action": "final", "text": f"Saved: {work['saved_path']}"}

    if work["approved"]:
        return {"action": "call_tool", "tool": "save_menu",
                "args": {"target_calories": target, "days": [{"day": 1, "items": work["draft_menu"]}]}}

    total = work["draft_calories"]
    in_range = abs(total - target) <= 0.10 * target
    lines = ", ".join(f"{x['recipe_id']} x{x['servings']}" for x in work["draft_menu"])
    if not in_range:
        return {"action": "final", "text": f"Closest menu I found: {lines} = {total} kcal, "
                                           f"more than 10% from {target}. Not saving."}
    return {"action": "final", "needs_approval": True,
            "text": f"Menu for one day: {lines}. Total {total} kcal (calculate_nutrition). Save it?"}


# ------------------------------------------------------------------ observe: tool result -> state

def _observe(state, tool, args, result):
    if result["status"] != "ok":
        return {"last_error": result["error"]}
    data = result["data"]
    if tool == "search_recipes":
        meal = args.get("meal_type") or "any"
        return {"found": {**state.found, meal: data["results"]}, "last_error": None}
    if tool == "calculate_nutrition":
        return {"draft_menu": [{"recipe_id": x["recipe_id"], "servings": x["servings"]} for x in data["lines"]],
                "draft_calories": data["total_calories"], "last_error": None}
    if tool == "save_menu":
        return {"saved_path": data["path"], "last_error": None}
    return {"last_error": None}


# ------------------------------------------------------------------ the loop

def run_turn(state: AgentState, user_text: str, session, model=mock_model,
             strategy="prefs", approve=None, trace=None):
    """One user message -> the agent works until it stops. Returns the new state.
    approve: function the HUMAN answers with (True/False). None = stop and wait for approval."""
    trace = trace if trace is not None else []
    state = apply_event(state, "user", user_text, status="running")
    trace.append({"step": state.step, "event": "USER_MESSAGE", "thread_id": state.thread_id, "text": user_text})

    while True:
        if state.step >= MAX_STEPS:                      # checked first, before every model call
            state = state.model_copy(update={"status": "stopped_budget"})
            trace.append({"step": state.step, "event": "BUDGET_EXHAUSTED"})
            break

        context = build_context(state, session.prefs.get(state.user_id), strategy)
        decision = model(context)
        rec = {"step": state.step + 1, "context_lines": len(context),
               "context_chars": sum(len(x) for x in context), "decision": decision["action"]}
        updates = {}
        if "request" in decision:
            updates.update(decision["request"])          # the model read these from the text

        if decision["action"] == "call_tool":
            t0 = time.time()
            result = run_tool(decision["tool"], decision["args"], session)
            log = session.log[-1]
            rec.update({"tool": decision["tool"], "args": decision["args"], "status": result["status"],
                        "error": result.get("error", {}).get("type", ""),
                        "attempts": log["attempts"], "latency_ms": int((time.time() - t0) * 1000)})
            state = apply_event(state, "assistant", f"call {decision['tool']} {json.dumps(decision['args'])}",
                                **updates)
            state = apply_event(state, "tool", json.dumps(result)[:500],
                                **_observe(state, decision["tool"], decision["args"], result))
            trace.append(rec)
            continue

        if decision["action"] == "ask_user":
            state = apply_event(state, "assistant", decision["question"], status="waiting_for_user", **updates)
            rec["text"] = decision["question"]
            trace.append(rec)
            break

        # final answer
        status = "waiting_for_approval" if decision.get("needs_approval") else (
            "failed" if state.last_error else "done")
        state = apply_event(state, "assistant", decision["text"], status=status, **updates)
        rec["text"] = decision["text"]
        trace.append(rec)

        if status == "waiting_for_approval" and approve is not None:
            yes = approve(decision["text"])              # the human decides, not the model
            trace.append({"step": state.step, "event": "APPROVED" if yes else "REJECTED"})
            if not yes:
                state = apply_event(state, "user", "no", status="done")
                break
            session.approved = True                      # only code sets this
            state = apply_event(state, "user", "yes, save it", status="running", approved=True)
            continue
        break

    return state


def save_trace(trace, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in trace) + "\n", encoding="utf-8")
