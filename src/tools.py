"""The 5 tools of the nutrition menu agent and their contracts (lesson 2).

The model only REQUESTS a tool (name + args). Our code decides and runs it:
    check (allowed? valid input? approved?) -> run with timeout -> retry only transient errors -> structured result
Every result has the same shape:
    {"status": "ok", "data": {...}}
    {"status": "error", "error": {"type": ..., "message": ..., "retryable": ...}}
"""
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "recipes.json"

RETRIES = 2           # 1 try + 2 retries = 3 attempts, like in our proposal
TIMEOUT_SEC = 5
BACKOFF_SEC = 0.5     # wait 0.5s, then 1s (exponential backoff)

MealType = Literal["breakfast", "lunch", "dinner"]
Tag = Literal["vegetarian", "vegan", "gluten_free"]
Allergen = Literal["gluten", "dairy", "eggs", "nuts", "peanuts", "soy", "fish", "sesame"]


def ok(data):
    return {"status": "ok", "data": data}


def err(kind, msg, retryable=False):
    return {"status": "error", "error": {"type": kind, "message": msg, "retryable": retryable}}


class TransientError(Exception):
    """May work if we try again: service busy, timeout."""


class PermanentError(Exception):
    """Trying again won't help: e.g. the recipe does not exist."""

    def __init__(self, kind, msg):
        super().__init__(msg)
        self.kind = kind
        self.msg = msg


# ------------------------------------------------------------------ storage (the "outside world")
# fail_next and delay are MOCK settings, used only to simulate failures in tests and demos.

class RecipeStore:
    def __init__(self, path=DATA_FILE, fail_next=0, delay=0.0):
        recipes = json.loads(Path(path).read_text(encoding="utf-8"))
        self.recipes = {r["recipe_id"]: r for r in recipes}
        self.fail_next = fail_next   # MOCK: the next N calls fail with a transient error
        self.delay = delay           # MOCK: how many seconds the "service" takes to answer
        self.calls = 0

    def _call(self, timeout):
        self.calls += 1
        if self.delay > timeout:
            raise TransientError(f"timeout after {timeout}s")
        if self.fail_next > 0:
            self.fail_next -= 1
            raise TransientError("recipe store unavailable (503)")

    def all(self, timeout):
        self._call(timeout)
        return list(self.recipes.values())

    def get(self, recipe_id, timeout):
        self._call(timeout)
        if recipe_id not in self.recipes:
            raise PermanentError("not_found", f"recipe {recipe_id} is not in the database")
        return self.recipes[recipe_id]


class PreferenceStore:
    """Long-term memory, one namespace per user_id."""

    def __init__(self, fail_next=0):
        self.data = {}
        self.fail_next = fail_next   # MOCK

    def put(self, user_id, prefs):
        if self.fail_next > 0:
            self.fail_next -= 1
            raise TransientError("preference store busy")
        self.data[user_id] = dict(prefs)

    def get(self, user_id):
        return dict(self.data[user_id]) if user_id in self.data else None

    def delete(self, user_id):
        self.data.pop(user_id, None)


class MenuStore:
    """Saves approved menus as JSON files."""

    def __init__(self, folder, fail_next=0):
        self.folder = Path(folder)
        self.fail_next = fail_next   # MOCK
        self.writes = 0

    def write(self, name, content):
        if self.fail_next > 0:
            self.fail_next -= 1
            raise TransientError("disk busy")
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / name
        path.write_text(json.dumps(content, indent=2, ensure_ascii=False), encoding="utf-8")
        self.writes += 1
        return str(path)


@dataclass
class Session:
    """Comes from the session, NOT from the model. The model can't change these."""
    user_id: str
    thread_id: str
    recipes: RecipeStore
    prefs: PreferenceStore
    menus: MenuStore
    approved: bool = False      # set to True only by our code, after the human said yes
    timeout: float = TIMEOUT_SEC
    log: list = field(default_factory=list)   # every decision: executed or rejected, and why


# ------------------------------------------------------------------ input / output schemas

class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")   # an unexpected field is rejected


class SearchArgs(Args):
    query: str = Field(min_length=2, max_length=200)
    meal_type: Optional[MealType] = None
    tags: list[Tag] = Field(default_factory=list)
    exclude_allergens: list[Allergen] = Field(default_factory=list)
    top_k: int = Field(default=5, ge=1, le=5)


class RecipeHit(BaseModel):
    recipe_id: str
    name: str
    meal_type: str
    calories: int
    protein_g: int
    tags: list[str]
    allergens: list[str]


class SearchResult(BaseModel):
    results: list[RecipeHit]


class Portion(Args):
    recipe_id: str = Field(pattern=r"^R\d{2}$")
    servings: float = Field(default=1.0, ge=0.5, le=3)


class NutritionArgs(Args):
    items: list[Portion] = Field(min_length=1, max_length=10)


class NutritionLine(BaseModel):
    recipe_id: str      # every number has a source
    servings: float
    calories: float
    protein_g: float


class NutritionResult(BaseModel):
    total_calories: float
    total_protein_g: float
    lines: list[NutritionLine]


class DayPlan(Args):
    day: int = Field(ge=1, le=7)
    items: list[Portion] = Field(min_length=1, max_length=3)    # one per meal


class ShoppingArgs(Args):
    days: list[DayPlan] = Field(min_length=1, max_length=7)


class ShoppingItem(BaseModel):
    name: str
    qty: float
    unit: str


class ShoppingResult(BaseModel):
    items: list[ShoppingItem]


class SavePrefsArgs(Args):
    # no user_id field: the model cannot choose whose memory
    target_calories: int = Field(ge=1200, le=4000)
    tags: list[Tag] = Field(default_factory=list)
    exclude_allergens: list[Allergen] = Field(default_factory=list)


class SavePrefsResult(BaseModel):
    saved: bool


class SaveMenuArgs(Args):
    target_calories: int = Field(ge=1200, le=4000)
    days: list[DayPlan] = Field(min_length=1, max_length=7)


class SaveMenuResult(BaseModel):
    path: str
    duplicate: bool     # True = this exact menu was saved before, nothing new was written


# ------------------------------------------------------------------ the tools

def search_recipes(a: SearchArgs, s: Session):
    words = [w for w in a.query.lower().split() if len(w) > 1]
    scored = []
    for r in s.recipes.all(s.timeout):
        if a.meal_type and r["meal_type"] != a.meal_type:
            continue
        if not set(a.tags) <= set(r["tags"]):
            continue
        if set(a.exclude_allergens) & set(r["allergens"]):
            continue        # allergens are filtered by code, not by the model
        text = " ".join([r["name"], r["meal_type"], *r["tags"],
                         *[i["name"] for i in r["ingredients"]]]).lower()
        score = sum(1 for w in words if w in text)
        if score > 0:
            scored.append((score, r))
    scored.sort(key=lambda x: (-x[0], x[1]["recipe_id"]))
    # an empty list is a valid answer ("not found"). We never invent recipes.
    return {"results": [{k: r[k] for k in RecipeHit.model_fields} for _, r in scored[:a.top_k]]}


def calculate_nutrition(a: NutritionArgs, s: Session):
    lines = []
    for p in a.items:
        r = s.recipes.get(p.recipe_id, s.timeout)
        lines.append({"recipe_id": p.recipe_id, "servings": p.servings,
                      "calories": round(r["calories"] * p.servings, 1),
                      "protein_g": round(r["protein_g"] * p.servings, 1)})
    return {"total_calories": round(sum(x["calories"] for x in lines), 1),
            "total_protein_g": round(sum(x["protein_g"] for x in lines), 1),
            "lines": lines}


def build_shopping_list(a: ShoppingArgs, s: Session):
    totals = {}
    for day in a.days:
        for p in day.items:
            for ing in s.recipes.get(p.recipe_id, s.timeout)["ingredients"]:
                key = (ing["name"], ing["unit"])   # different units stay on separate lines
                totals[key] = totals.get(key, 0) + ing["qty"] * p.servings
    return {"items": [{"name": n, "qty": round(q, 2), "unit": u} for (n, u), q in sorted(totals.items())]}


def save_preferences(a: SavePrefsArgs, s: Session):
    s.prefs.put(s.user_id, a.model_dump())      # user_id from the session
    return {"saved": True}


def save_menu(a: SaveMenuArgs, s: Session):
    for day in a.days:                          # check every recipe before writing anything
        for p in day.items:
            s.recipes.get(p.recipe_id, s.timeout)
    content = {"thread_id": s.thread_id, **a.model_dump()}
    # idempotency key: same conversation + same menu = same file name, so no double save
    key = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()[:12]
    name = f"menu_{key}.json"
    if (s.menus.folder / name).exists():
        return {"path": str(s.menus.folder / name), "duplicate": True}
    return {"path": s.menus.write(name, content), "duplicate": False}


# ------------------------------------------------------------------ contracts

TOOLS = {
    "search_recipes": {
        "description": "Search the recipe database and return up to 5 matching recipes, each with its "
                       "recipe_id as the source. Use it to find dishes for a meal. Filters by meal type, "
                       "tags and allergens. Does not calculate totals. query: 2-200 chars.",
        "kind": "read", "needs_approval": False,
        "args": SearchArgs, "result": SearchResult, "fn": search_recipes},
    "calculate_nutrition": {
        "description": "Calculate total calories and protein for a list of recipe_ids and servings "
                       "(0.5-3 each). Use it instead of guessing numbers. Numbers come only from the database.",
        "kind": "compute", "needs_approval": False,
        "args": NutritionArgs, "result": NutritionResult, "fn": calculate_nutrition},
    "build_shopping_list": {
        "description": "Sum the ingredients of all recipes in the menu, times the servings (1-7 days, 1-3 recipes a day).",
        "kind": "compute", "needs_approval": False,
        "args": ShoppingArgs, "result": ShoppingResult, "fn": build_shopping_list},
    "save_preferences": {
        "description": "Save the current user's calorie target and preferences for next time. "
                       "Only when the user asked to save. Never medical or personal details.",
        "kind": "memory", "needs_approval": False,
        "args": SavePrefsArgs, "result": SavePrefsResult, "fn": save_preferences},
    "save_menu": {
        "description": "Save the final menu to a JSON file. Only after the user approved it.",
        "kind": "write", "needs_approval": True,
        "args": SaveMenuArgs, "result": SaveMenuResult, "fn": save_menu},
}

ALLOWED_TOOLS = set(TOOLS)


def contracts():
    """Name, description, input schema and output schema of every tool (what the model sees)."""
    return [{"name": name, "description": t["description"], "kind": t["kind"],
             "needs_approval": t["needs_approval"],
             "input_schema": t["args"].model_json_schema(),
             "output_schema": t["result"].model_json_schema()} for name, t in TOOLS.items()]


# ------------------------------------------------------------------ check + run_tool

def check(name, raw_args, session):
    """Validation + permission, before anything runs. Returns (args, problem)."""
    if name not in ALLOWED_TOOLS:
        return None, ("permission_denied", f"{name} is not an allowed tool")
    try:
        args = TOOLS[name]["args"](**(raw_args or {}))
    except (ValidationError, TypeError) as e:
        return None, ("invalid_input", _short(e))
    if TOOLS[name]["needs_approval"] and not session.approved:
        return None, ("permission_denied", f"{name} needs human approval first")
    return args, None


def _short(e):
    if isinstance(e, ValidationError):
        return "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())
    return str(e)


def _record(session, name, raw_args, decision, attempts, result, t0):
    session.log.append({"step": len(session.log) + 1, "tool": name, "args": raw_args,
                        "decision": decision, "attempts": attempts,
                        "status": result["status"],
                        "error": result.get("error", {}).get("type", ""),
                        "latency_ms": int((time.time() - t0) * 1000)})


def run_tool(name, raw_args, session, retries=RETRIES):
    t0 = time.time()
    args, problem = check(name, raw_args, session)
    if problem:
        result = err(*problem)                    # rejected, never executed
        _record(session, name, raw_args, "rejected", 0, result, t0)
        return result

    tool = TOOLS[name]
    last = ""
    for attempt in range(retries + 1):
        try:
            data = tool["fn"](args, session)
            result = ok(tool["result"](**data).model_dump())   # check our own output too
            _record(session, name, raw_args, "executed", attempt + 1, result, t0)
            return result
        except TransientError as e:
            last = str(e)
            if attempt < retries:
                time.sleep(BACKOFF_SEC * 2 ** attempt)      # exponential backoff
        except PermanentError as e:
            result = err(e.kind, e.msg)            # don't retry the same input
            _record(session, name, raw_args, "executed", attempt + 1, result, t0)
            return result

    result = err("service_unavailable", f"retries exhausted ({retries + 1} attempts): {last}", retryable=True)
    _record(session, name, raw_args, "executed", retries + 1, result, t0)
    return result
