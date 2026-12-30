"""Milestone 2: the same agent as a LangGraph graph (lessons 4-5).

Built like the "port" in the lesson 5 class notebook:
  - State is a TypedDict. Lists that only grow have a reducer (operator.add).
  - Every node returns only what changed, plus an "event".
  - by_event() reads the event, and a path map (dict) says where to go next.
  - ask_user and await_approval stop the run with interrupt(), and continue with Command(resume=...).
  - The step budget (max_steps) is checked first in the agent and tools nodes.
    recursion_limit of LangGraph is only a safety net.

The decision functions are the ones from milestone 1 (mock_model / GeminiModel, build_context, run_tool),
so the logic did not change, only the way the steps are connected.
"""
import functools
import json
import operator
import time
from typing import Annotated, Callable, Optional

from typing_extensions import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from src import tools as tools_module
from src.agent import _read_request, mock_model
from src.state import MAX_STEPS, AgentState, Message, build_context
from src.tools import MenuStore, PreferenceStore, RecipeStore, Session, TOOLS, run_tool

MAX_ATTEMPTS = 3      # 1 try + 2 retries for a transient error, like in milestone 1
REMEMBER_WORDS = ["remember", "save my preferences", "תזכור", "תשמור את ההעדפות"]


# ============================================================ 1. the State
def merge_dict(old: dict, new: dict) -> dict:
    """Reducer for "found": a search for one meal adds a key and does not delete the other meals."""
    return {**old, **new}


class State(TypedDict):
    messages: Annotated[list[dict], operator.add]     # grows: every node returns only the new messages
    target_calories: Optional[int]
    tags: list[str]
    exclude_allergens: list[str]
    found: Annotated[dict, merge_dict]                # meal_type -> results of search_recipes
    draft_menu: list[dict]
    draft_calories: Optional[float]
    shopping_list: list[dict]
    prefs_saved: bool
    approved: bool                                    # set only by await_approval (the human)
    saved_path: Optional[str]
    last_error: Optional[dict]
    pending: dict                                     # the tool call the model asked for: {"tool", "args"}
    attempts: int                                     # attempts of the pending tool call
    results: Annotated[list[dict], operator.add]      # one line per tool attempt (tool, status, error)
    step: int                                         # tool attempts so far
    max_steps: int
    question: str
    answer: str
    status: str                                       # "" while running, then DONE / FAILED / STOPPED_BUDGET
    event: str                                        # what the last node decided; by_event reads it
    trace: Annotated[list[str], operator.add]         # "NODE:EVENT" for every node that ran


def new_input(text: str, max_steps: int = MAX_STEPS) -> State:
    """The first state of a run, from the user's message."""
    return {"messages": [{"role": "user", "content": text}], "target_calories": None, "tags": [],
            "exclude_allergens": [], "found": {}, "draft_menu": [], "draft_calories": None,
            "shopping_list": [], "prefs_saved": False, "approved": False, "saved_path": None,
            "last_error": None, "pending": {}, "attempts": 0, "results": [], "step": 0,
            "max_steps": max_steps, "question": "", "answer": "", "status": "", "event": "", "trace": []}


def config(thread_id: str, user_id: str = "demo_user", **extra) -> dict:
    """Run settings: which conversation (thread_id) and whose (user_id). Comes from the session, not the model."""
    return {"configurable": {"thread_id": thread_id, "user_id": user_id}, **extra}


def as_agent_state(state: State, thread_id: str, user_id: str) -> AgentState:
    """Adapter: builds the milestone 1 AgentState, so build_context() works without changes."""
    return AgentState(thread_id=thread_id, user_id=user_id, step=state["step"],
                      messages=[Message(**m) for m in state["messages"]],
                      target_calories=state["target_calories"], tags=state["tags"],
                      exclude_allergens=state["exclude_allergens"], found=state["found"],
                      draft_menu=state["draft_menu"], draft_calories=state["draft_calories"],
                      approved=state["approved"], saved_path=state["saved_path"],
                      last_error=state["last_error"])


def graph_context(state: State, thread_id: str, user_id: str, prefs: PreferenceStore) -> list[str]:
    """What the model sees: the milestone 1 context + two fields that are new in milestone 2."""
    ctx = build_context(as_agent_state(state, thread_id, user_id), prefs.get(user_id), "prefs")
    work = json.loads(ctx[-1][len("[work] "):])
    work.update(prefs_saved=state["prefs_saved"], shopping_items=len(state["shopping_list"]))
    return ctx[:-1] + ["[work] " + json.dumps(work, ensure_ascii=False)]


def traced(name: str):
    """Decorator: writes one line "NODE:EVENT" to the trace for every node that ran (like in class)."""
    def deco(fn: Callable):
        @functools.wraps(fn)
        def wrapper(state: State, *args, **kwargs) -> dict:
            upd = fn(state, *args, **kwargs)
            label = f"{name}:{upd['event']}" if "event" in upd else name
            return {**upd, "trace": [label]}
        return wrapper
    return deco


# ============================================================ 2. the mock model (MOCK) for the graph
def graph_mock_model(context: list[str]) -> dict:
    """The milestone 1 mock_model + the two tools it did not use yet:
    save_preferences (when the user asked to remember) and build_shopping_list (after saving)."""
    work = json.loads(context[-1][len("[work] "):])
    req = _read_request(context)
    target = req["target_calories"]
    request = {k: req[k] for k in ("target_calories", "tags", "exclude_allergens")}
    asked_to_remember = any(w in line.lower() for line in context if line.startswith("user: ")
                            for w in REMEMBER_WORDS)
    target_ok = target is not None and 1200 <= target <= 4000

    if asked_to_remember and target_ok and not work["prefs_saved"] and not req["medical"] \
            and not work["last_error"]:
        return {"action": "call_tool", "request": request, "tool": "save_preferences", "args": request}
    if work["saved_path"] and not work["shopping_items"] and not work["last_error"]:
        return {"action": "call_tool", "tool": "build_shopping_list",
                "args": {"days": [{"day": 1, "items": work["draft_menu"]}]}}
    if work["saved_path"]:
        return {"action": "final", "text": f"Saved: {work['saved_path']}. "
                                           f"Shopping list: {work['shopping_items']} items."}
    return mock_model(context)


# Extra rules for the real model (Gemini) in the graph, for the two fields that are new in milestone 2.
GEMINI_GRAPH_RULES = ("If the user asked to remember the preferences and [work].prefs_saved is false, call save_preferences "
                      "once with target_calories, tags and exclude_allergens. After save_menu worked ([work].saved_path "
                      "is set) and [work].shopping_items is 0, call build_shopping_list once with the saved menu "
                      "(days: [{day: 1, items: draft_menu}]). Then answer final with the path.")


def gemini_model():
    """The real model for the graph. Only when GEMINI_API_KEY is set (Colab Secrets)."""
    from src.llm import GeminiModel
    return GeminiModel(extra_rules=GEMINI_GRAPH_RULES)


# ============================================================ 3. the nodes
def observe(state: State, tool: str, args: dict, result: dict) -> dict:
    """Tool result -> partial state update (the milestone 1 _observe, for the graph fields)."""
    if result["status"] != "ok":
        return {"last_error": result["error"]}
    data = result["data"]
    upd = {"last_error": None}
    if tool == "search_recipes":
        upd["found"] = {args.get("meal_type") or "any": data["results"]}    # the reducer merges it
    elif tool == "calculate_nutrition":
        upd["draft_menu"] = [{"recipe_id": x["recipe_id"], "servings": x["servings"]} for x in data["lines"]]
        upd["draft_calories"] = data["total_calories"]
        upd["approved"] = False                    # a new draft needs a new approval
    elif tool == "build_shopping_list":
        upd["shopping_list"] = data["items"]
    elif tool == "save_preferences":
        upd["prefs_saved"] = True
    elif tool == "save_menu":
        upd["saved_path"] = data["path"]
    return upd


def approval_question(state: State, recipes: RecipeStore) -> str:
    """The approval question, written by OUR CODE from the calculated draft in the State.
    The model's own wording is not used, so the human always approves the menu that will be saved."""
    if not state["draft_menu"]:
        return "The model asked to save a menu, but no menu was calculated yet. Approve?"
    lines = []
    for item in state["draft_menu"]:
        r = recipes.recipes.get(item["recipe_id"], {"name": item["recipe_id"], "calories": 0})
        lines.append(f"{r['name']} ({item['recipe_id']}) x{item['servings']:g} = {r['calories'] * item['servings']:g} kcal")
    target = f", target {state['target_calories']}" if state["target_calories"] else ""
    return (f"Menu for one day: {'; '.join(lines)}. Total {state['draft_calories']:g} kcal "
            f"(calculate_nutrition){target}. Save it?")


def save_args_from_draft(state: State, call: dict) -> Optional[dict]:
    """save_menu always saves the draft the human approved, not what the model wrote in the call."""
    if not state["draft_menu"]:
        return None
    target = state["target_calories"] or (call.get("args") or {}).get("target_calories")
    return {"target_calories": target, "days": [{"day": 1, "items": state["draft_menu"]}]}


def make_agent_node(model: Callable, prefs: PreferenceStore, recipes: RecipeStore):
    """The model decides the next action. The code only turns the decision into an event."""
    @traced("AGENT")
    def agent_node(state: State, config) -> dict:
        if state["step"] >= state["max_steps"]:            # first check: the budget
            return {"event": "BUDGET_EXHAUSTED"}
        c = config["configurable"]
        decision = model(graph_context(state, c["thread_id"], c["user_id"], prefs))
        upd = dict(decision.get("request") or {})          # what the model read from the text
        action = decision["action"]
        if action == "call_tool":
            msg = f"call {decision['tool']} {json.dumps(decision['args'], ensure_ascii=False)}"
            return {**upd, "messages": [{"role": "assistant", "content": msg}],
                    "pending": {"tool": decision["tool"], "args": decision["args"]}, "attempts": 0,
                    "event": "TOOL_CALL"}
        if action == "ask_user":
            return {**upd, "question": decision["question"],
                    "messages": [{"role": "assistant", "content": decision["question"]}], "event": "ASK_USER"}
        if decision.get("needs_approval") and state["draft_menu"]:
            question = approval_question({**state, **upd}, recipes)    # our code writes it, from the State
            return {**upd, "question": question,
                    "messages": [{"role": "assistant", "content": question}], "event": "NEEDS_APPROVAL"}
        event = "FAILED" if state["last_error"] else "ANSWER"
        return {**upd, "answer": decision["text"], "event": event}
    return agent_node


def make_tools_node(recipes: RecipeStore, prefs: PreferenceStore, menus: MenuStore):
    """Runs the tool the model asked for, ONE attempt per visit. Our code checks, the model only asks."""
    @traced("TOOLS")
    def tools_node(state: State, config) -> dict:
        if state["step"] >= state["max_steps"]:            # first check: the budget
            return {"event": "BUDGET_EXHAUSTED"}
        call = state["pending"]
        if TOOLS.get(call["tool"], {}).get("needs_approval") and not state["approved"]:
            return {"event": "NEEDS_APPROVAL",                # a write waits for a human, the tool does not run
                    "question": approval_question(state, recipes)}
        if call["tool"] == "save_menu":                      # save exactly the approved draft
            args = save_args_from_draft(state, call)
            if args is None:
                return {"step": state["step"] + 1, "event": "TOOL_FAILED",
                        "last_error": {"type": "permission_denied", "retryable": False,
                                       "message": "no calculated menu to save"},
                        "results": [{"tool": "save_menu", "attempt": 1, "status": "error",
                                     "error": "permission_denied"}]}
            call = {**call, "args": args}
        if state["attempts"] > 0:                          # wait before a retry: 0.5s, then 1s
            time.sleep(tools_module.BACKOFF_SEC * 2 ** (state["attempts"] - 1))
        c = config["configurable"]
        session = Session(user_id=c["user_id"], thread_id=c["thread_id"], recipes=recipes,
                          prefs=prefs, menus=menus, approved=state["approved"])
        result = run_tool(call["tool"], call["args"], session, retries=0)   # the graph does the retries
        attempts = state["attempts"] + 1
        upd = {"step": state["step"] + 1, "attempts": attempts,
               "results": [{"tool": call["tool"], "attempt": attempts, "status": result["status"],
                            "error": result.get("error", {}).get("type", "")}]}
        if result["status"] == "ok":
            return {**upd, **observe(state, call["tool"], call["args"], result),
                    "messages": [{"role": "tool", "content": json.dumps(result, ensure_ascii=False)[:500]}],
                    "event": "TOOL_OK"}
        if result["error"]["retryable"] and attempts < MAX_ATTEMPTS:
            return {**upd, "event": "TOOL_RETRY"}
        if result["error"]["type"] == "service_unavailable":
            result["error"]["message"] = f"failed {attempts} times: {result['error']['message']}"
        return {**upd, **observe(state, call["tool"], call["args"], result),
                "messages": [{"role": "tool", "content": json.dumps(result, ensure_ascii=False)[:500]}],
                "event": "TOOL_FAILED"}
    return tools_node


@traced("ASK_USER")
def ask_user_node(state: State) -> dict:
    reply = interrupt({"question": state["question"]})     # the run stops here and goes back to the caller
    return {"messages": [{"role": "user", "content": str(reply)}], "question": "", "event": "USER_REPLIED"}


def is_yes(answer) -> bool:
    if isinstance(answer, bool):
        return answer
    return str(answer).strip().lower() in ("y", "yes", "כן", "ok", "save")


@traced("AWAIT_APPROVAL")
def await_approval_node(state: State) -> dict:
    answer = interrupt({"question": state["question"]})    # no side effect before this line
    if is_yes(answer):
        return {"approved": True, "question": "", "event": "APPROVED",
                "messages": [{"role": "user", "content": "yes, save it"}]}
    return {"approved": False, "question": "", "answer": "OK, the menu was not saved.", "event": "REJECTED",
            "messages": [{"role": "user", "content": "no"}]}


@traced("RESPOND")
def respond_node(state: State) -> dict:
    return {"status": "DONE", "messages": [{"role": "assistant", "content": state["answer"]}]}


def make_terminal_node(name: str, message: Optional[str] = None):
    """End node: writes why the run stopped and a message to the user."""
    @traced(name)
    def node(state: State) -> dict:
        text = message or state["answer"]
        return {"status": name, "answer": text, "messages": [{"role": "assistant", "content": text}]}
    return node


# ============================================================ 4. the edges: one path map per node
AFTER_AGENT = {
    "TOOL_CALL": "tools",
    "ASK_USER": "ask_user",
    "NEEDS_APPROVAL": "await_approval",
    "ANSWER": "respond",
    "FAILED": "failed",
    "BUDGET_EXHAUSTED": "stopped_budget",
}
AFTER_TOOLS = {
    "TOOL_OK": "agent",              # the model-tools loop
    "TOOL_RETRY": "tools",           # transient error: try again (bounded by MAX_ATTEMPTS and the budget)
    "TOOL_FAILED": "agent",          # the model sees the error and decides what to tell the user
    "NEEDS_APPROVAL": "await_approval",
    "BUDGET_EXHAUSTED": "stopped_budget",
}
AFTER_APPROVAL = {"APPROVED": "agent", "REJECTED": "respond"}


def by_event(state: State) -> str:
    """Routing function: the node already decided an event, the path map decides where to go."""
    return state["event"]


def build_graph(model: Callable = graph_mock_model, recipes: Optional[RecipeStore] = None,
                prefs: Optional[PreferenceStore] = None, menus: Optional[MenuStore] = None,
                checkpointer=None):
    """Builds and compiles the graph. The stores are shared by all threads; each thread has its own state."""
    recipes = recipes or RecipeStore()
    prefs = prefs or PreferenceStore()
    menus = menus or MenuStore("output/menus")
    b = StateGraph(State)
    b.add_node("agent", make_agent_node(model, prefs, recipes))
    b.add_node("tools", make_tools_node(recipes, prefs, menus))
    b.add_node("ask_user", ask_user_node)
    b.add_node("await_approval", await_approval_node)
    b.add_node("respond", respond_node)
    b.add_node("failed", make_terminal_node("FAILED"))
    b.add_node("stopped_budget", make_terminal_node("STOPPED_BUDGET", "I stopped: the step budget ran out. "
                                                                      "Nothing was saved."))
    b.add_edge(START, "agent")
    b.add_conditional_edges("agent", by_event, AFTER_AGENT)
    b.add_conditional_edges("tools", by_event, AFTER_TOOLS)
    b.add_edge("ask_user", "agent")                        # one event only, so a fixed edge
    b.add_conditional_edges("await_approval", by_event, AFTER_APPROVAL)
    for end_node in ("respond", "failed", "stopped_budget"):
        b.add_edge(end_node, END)
    return b.compile(checkpointer=checkpointer if checkpointer is not None else InMemorySaver())


# ============================================================ 5. helpers for running and printing
def question_of(out: dict) -> Optional[str]:
    """If the run stopped, invoke returns the state and also __interrupt__ with the question."""
    pending = out.get("__interrupt__")
    return pending[0].value["question"] if pending else None


def run_stream(graph, inp, cfg) -> list[dict]:
    """Runs the graph with stream_mode="updates" and returns one record per node:
    which node ran, the event, and which state fields it changed. This is our trace."""
    records = []
    for chunk in graph.stream(inp, cfg, stream_mode="updates"):
        for node, upd in chunk.items():
            if node == "__interrupt__":
                records.append({"node": "__interrupt__", "question": upd[0].value["question"]})
                continue
            upd = upd or {}
            rec = {"node": node, "event": upd.get("event", ""),
                   "changed": sorted(k for k in upd if k not in ("trace", "event"))}
            for key in ("step", "status", "answer", "question", "draft_calories", "saved_path", "approved"):
                if key in upd and upd[key] not in ("", None):
                    rec[key] = upd[key]
            if "pending" in upd:
                rec["tool"] = upd["pending"]["tool"]
            if "results" in upd:
                rec["result"] = upd["results"][-1]
            records.append(rec)
    return records


def print_run(graph, cfg, title: str) -> None:
    """Prints the trace, the status and the answer or the question (like print_run in class)."""
    snap = graph.get_state(cfg)
    s = snap.values
    print(f"--- {title}")
    print("  trace :", " -> ".join(s["trace"]))
    print(f"  status: {s['status'] or '(paused at ' + ', '.join(snap.next) + ')'}"
          f" | steps used: {s['step']}/{s['max_steps']}")
    if s["status"]:
        print("  answer:", s["answer"])
    elif snap.tasks and snap.tasks[0].interrupts:
        print("  question:", snap.tasks[0].interrupts[0].value["question"])
