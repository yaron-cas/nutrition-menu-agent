"""State and memory tests (lesson 3): isolation between conversations and users, explicit updates, budget."""
import pytest

from src.compare import run_comparison
from src.state import MAX_STEPS, AgentState, ThreadStore, apply_event, build_context
from src.tools import PreferenceStore


def test_two_conversations_do_not_mix():
    threads = ThreadStore()
    a = threads.create("t-a", "user_a")
    b = threads.create("t-b", "user_b")
    a = apply_event(a, "user", "I am vegan, 1800 calories", target_calories=1800, tags=["vegan"])
    b = apply_event(b, "user", "menu with fish please", target_calories=2500)
    threads.save(a)
    threads.save(b)

    a2 = threads.get("t-a", "user_a")
    b2 = threads.get("t-b", "user_b")
    assert [m.content for m in a2.messages] == ["I am vegan, 1800 calories"]
    assert [m.content for m in b2.messages] == ["menu with fish please"]
    assert a2.target_calories == 1800 and b2.target_calories == 2500
    assert b2.tags == []                       # nothing leaked from a
    assert "vegan" not in " ".join(build_context(b2, strategy="full"))


def test_same_user_two_threads_start_clean():
    threads = ThreadStore()
    t1 = apply_event(threads.create("t1", "dana"), "user", "2000 calories", target_calories=2000)
    threads.save(t1)
    t2 = threads.create("t2", "dana")
    assert t2.messages == [] and t2.target_calories is None


def test_thread_of_another_user_is_denied():
    threads = ThreadStore()
    threads.create("t-a", "user_a")
    with pytest.raises(PermissionError):
        threads.get("t-a", "user_b")
    with pytest.raises(PermissionError):
        threads.save(AgentState(thread_id="t-a", user_id="user_b"))


def test_preferences_are_per_user():
    prefs = PreferenceStore()
    prefs.put("user_a", {"target_calories": 1800})
    assert prefs.get("user_b") is None
    prefs.delete("user_a")                     # the user can ask to delete what was saved
    assert prefs.get("user_a") is None


def test_apply_event_returns_new_state():
    s0 = AgentState(thread_id="t", user_id="u")
    s1 = apply_event(s0, "user", "hi")
    s2 = apply_event(s1, "assistant", "hello")
    assert s0.messages == [] and len(s1.messages) == 1    # the old state did not change
    assert s1.step == 0 and s2.step == 1                  # only assistant turns count


def test_budget_is_enforced():
    s = AgentState(thread_id="t", user_id="u", step=MAX_STEPS)
    with pytest.raises(RuntimeError):
        apply_event(s, "assistant", "one more")


def test_last_n_keeps_only_recent_messages():
    s = AgentState(thread_id="t", user_id="u")
    for i in range(10):
        s = apply_event(s, "user", f"msg {i}")
    ctx = build_context(s, strategy="last_n", last_n=4)
    assert "user: msg 0" not in ctx and "user: msg 9" in ctx
    assert len(ctx) == 1 + 4 + 1               # system + 4 messages + [work]


def test_comparison_full_vs_reduced():
    rows = {r["strategy"]: r for r in run_comparison(verbose=False)}
    assert rows["full"]["correct"] and rows["prefs"]["correct"]
    assert not rows["last_n"]["correct"]                  # lost "vegetarian, allergic to peanuts"
    assert rows["last_n"]["chars_sent"] < rows["full"]["chars_sent"]
