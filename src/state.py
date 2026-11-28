"""State, memory and context (lesson 3). Built like state_memory_reference.py from class.

Three different things:
  - AgentState: the state of ONE conversation (thread_id). Everything the agent knows is in this object.
  - ThreadStore: thread_id -> state. A thread can only be opened by the user who owns it.
  - PreferenceStore (in tools.py): long-term memory per user_id, shared by all conversations of that user.
build_context() is the ONLY function that decides what is sent to the model.
"""
import json
import math
from typing import Literal, Optional

from pydantic import BaseModel, Field

MAX_STEPS = 15        # step budget from our proposal

SYSTEM_PROMPT = ("You build a daily menu from the recipe database only. Every number must come from a tool. "
                 "If the calorie target is missing, ask. No medical advice. Never save without approval.")


# ============================================================ 1. state schema and explicit updates
class Message(BaseModel):
    role: Literal["user", "assistant", "tool"]
    content: str


class AgentState(BaseModel):
    """Application state of ONE conversation."""
    thread_id: str                  # which conversation
    user_id: str                    # who owns it (from the session, never from the model)
    step: int = 0                   # budget counter
    messages: list[Message] = Field(default_factory=list)
    # what the user asked for (the model reads it from the text, the code stores it here)
    target_calories: Optional[int] = None
    tags: list[str] = Field(default_factory=list)
    exclude_allergens: list[str] = Field(default_factory=list)
    # work in progress (filled from tool results)
    found: dict[str, list[dict]] = Field(default_factory=dict)   # meal_type -> results of search_recipes
    draft_menu: list[dict] = Field(default_factory=list)         # [{"recipe_id", "servings"}], one per meal
    draft_calories: Optional[float] = None                       # from calculate_nutrition, never guessed
    approved: bool = False          # set only by code, after the human said yes
    saved_path: Optional[str] = None
    last_error: Optional[dict] = None   # last tool error, so the model can decide what to do
    status: str = "running"         # running / waiting_for_user / waiting_for_approval / done / failed / stopped_budget


def apply_event(state: AgentState, role: str, content: str, **updates) -> AgentState:
    """Every state change goes through one function and returns a NEW state (the old one is not changed)."""
    if state.step >= MAX_STEPS and role == "assistant":
        raise RuntimeError("step budget exhausted")
    msgs = state.messages + [Message(role=role, content=content)]
    return state.model_copy(update={**updates, "messages": msgs,
                                    "step": state.step + (1 if role == "assistant" else 0)})


# ============================================================ 2. threads: separate conversations
class ThreadStore:
    """thread_id -> state. No global list of messages."""

    def __init__(self):
        self._threads: dict[str, AgentState] = {}

    def create(self, thread_id: str, user_id: str) -> AgentState:
        if thread_id in self._threads:
            raise ValueError(f"thread {thread_id} already exists")
        self._threads[thread_id] = AgentState(thread_id=thread_id, user_id=user_id)
        return self._threads[thread_id]

    def get(self, thread_id: str, user_id: str) -> AgentState:
        state = self._threads[thread_id]
        if state.user_id != user_id:                      # isolation check, in code
            raise PermissionError("thread belongs to another user")
        return state

    def save(self, state: AgentState) -> None:
        self.get(state.thread_id, state.user_id)         # same check on write
        self._threads[state.thread_id] = state


# ============================================================ 3. context builder
def approx_tokens(text: str) -> int:
    """Rough estimate (about 4 characters per token). Good enough to COMPARE strategies."""
    return math.ceil(len(text) / 4)


def context_tokens(ctx: list[str]) -> int:
    return sum(approx_tokens(c) for c in ctx)


def work_summary(state: AgentState) -> str:
    """The structured state of the current task. Short, and the model needs it in every strategy."""
    found = {meal: [{k: r[k] for k in ("recipe_id", "calories")} for r in rs] for meal, rs in state.found.items()}
    return "[work] " + json.dumps({
        "target_calories": state.target_calories, "tags": state.tags,
        "exclude_allergens": state.exclude_allergens, "found": found,
        "draft_menu": state.draft_menu, "draft_calories": state.draft_calories,
        "approved": state.approved, "saved_path": state.saved_path, "last_error": state.last_error,
    }, ensure_ascii=False)


def build_context(state: AgentState, saved_prefs: Optional[dict] = None,
                  strategy: str = "prefs", last_n: int = 4) -> list[str]:
    """Return what is actually sent to the model, as a list of strings (system first).
    full   : all the messages
    last_n : only the last N messages
    prefs  : saved preferences of this user + last N messages (what our proposal chose)
    The [work] line (state of the current task) is always added at the end.
    """
    ctx = [SYSTEM_PROMPT]
    if strategy == "full":
        chosen = state.messages
    elif strategy == "last_n":
        chosen = state.messages[-last_n:]
    elif strategy == "prefs":
        if saved_prefs:
            ctx.append(f"[saved preferences] {json.dumps(saved_prefs)}")
        chosen = state.messages[-last_n:]
    else:
        raise ValueError(f"unknown strategy {strategy}")
    return ctx + [f"{m.role}: {m.content}" for m in chosen] + [work_summary(state)]
