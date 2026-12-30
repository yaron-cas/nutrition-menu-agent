"""Helpers for the class presentation notebook (presentation.ipynb).

They only READ the graph state and print it in a readable way. No agent logic here.
"""
import html
import subprocess
import tempfile

from src.graph import build_graph
from src.tools import MenuStore, PreferenceStore, RecipeStore

NODE_NAMES = {"AGENT": "agent", "TOOLS": "tools", "ASK_USER": "ask_user", "AWAIT_APPROVAL": "await_approval",
              "RESPOND": "respond", "FAILED": "failed", "STOPPED_BUDGET": "stopped_budget"}
STATUS_TEXT = {"DONE": ("הסתיים בהצלחה", "#1a7f37"), "FAILED": ("עצירה מבוקרת: כשל", "#b35900"),
               "STOPPED_BUDGET": ("עצירה מבוקרת: נגמר תקציב הצעדים", "#b35900")}
STYLE = "font-size:17px; line-height:1.6; direction:rtl; text-align:right; font-family:Arial, sans-serif"


def fresh_graph(fail_next: int = 0):
    """A new graph with empty memory. fail_next = how many times the recipe store fails first (MOCK)."""
    return build_graph(recipes=RecipeStore(fail_next=fail_next), prefs=PreferenceStore(),
                       menus=MenuStore(tempfile.mkdtemp()))


def commit_line() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
        date = subprocess.run(["git", "log", "-1", "--format=%cd", "--date=format:%d.%m.%Y %H:%M"],
                              capture_output=True, text=True).stdout.strip()
        return f"commit {sha} ({date})"
    except OSError:
        return "commit: unknown"


def test_summary() -> str:
    """Runs pytest, captures the output, and returns a short summary per test file."""
    out = subprocess.run(["python", "-m", "pytest", "-v", "--color=no", "--tb=line", "-p", "no:cacheprovider"],
                         capture_output=True, text=True).stdout
    per_file = {}
    for line in out.splitlines():
        if "::" in line and (" PASSED" in line or " FAILED" in line):
            name = line.split("::")[0].replace("tests/", "")
            ok, bad = per_file.get(name, (0, 0))
            per_file[name] = (ok + (" PASSED" in line), bad + (" FAILED" in line))
    last = [l for l in out.splitlines() if l.strip()][-1] if out.strip() else "pytest did not run"
    rows = [f"  {name:<18} {ok:>3} passed" + (f", {bad} FAILED" if bad else "") for name, (ok, bad) in per_file.items()]
    return "\n".join(rows + ["  " + "-" * 30, "  " + last.strip("= ")])


def _recipe(graph_recipes: RecipeStore, rid: str) -> dict:
    return graph_recipes.recipes.get(rid, {"name": rid, "meal_type": "", "calories": 0})


def show(graph, cfg, title: str, recipes: RecipeStore = None):
    """Readable summary of one run: status, path of nodes, steps, menu, and the question or the answer."""
    from IPython.display import HTML, display
    recipes = recipes or RecipeStore()
    snap = graph.get_state(cfg)
    s = snap.values
    parts = [f"<h3 style='margin:4px 0'>{html.escape(title)}</h3>"]

    if s["status"]:
        text, color = STATUS_TEXT[s["status"]]
    else:
        text, color = f"עצר ומחכה לאדם, בצומת {', '.join(snap.next)}", "#0b5cad"
    parts.append(f"<div><b>מצב:</b> <span style='color:{color}'><b>{text}</b></span>"
                 f" &nbsp;|&nbsp; <b>צעדים:</b> {s['step']} מתוך {s['max_steps']}</div>")

    path = [NODE_NAMES.get(t.split(':')[0], t) for t in s["trace"]]
    parts.append("<div><b>המסלול בגרף:</b> <span dir='ltr' style='font-family:monospace'>"
                 + html.escape(" → ".join(path)) + "</span></div>")

    req = []
    if s["target_calories"]:
        req.append(f"יעד {s['target_calories']} קלוריות")
    if s["tags"]:
        req.append("תגיות: " + ", ".join(s["tags"]))
    if s["exclude_allergens"]:
        req.append("בלי: " + ", ".join(s["exclude_allergens"]))
    if req:
        parts.append("<div><b>מה הסוכן הבין:</b> " + html.escape(" | ".join(req)) + "</div>")

    tries = [r for r in s["results"] if r["status"] != "ok"]
    if tries:
        parts.append("<div><b>כשלים בכלים:</b> <span dir='ltr'>" + html.escape(
            ", ".join(f"{r['tool']} attempt {r['attempt']}: {r['error']}" for r in tries)) + "</span></div>")

    if s["draft_menu"]:
        rows = []
        for item in s["draft_menu"]:
            r = _recipe(recipes, item["recipe_id"])
            rows.append(f"<tr><td>{item['recipe_id']}</td><td dir='ltr'>{html.escape(r['name'])}</td>"
                        f"<td>{r['meal_type']}</td><td>{item['servings']:g}</td>"
                        f"<td>{r['calories'] * item['servings']:g}</td></tr>")
        parts.append("<table style='border-collapse:collapse;margin:6px 0' border='1' cellpadding='4'>"
                     "<tr><th>מתכון</th><th>שם</th><th>ארוחה</th><th>מנות</th><th>קלוריות</th></tr>"
                     + "".join(rows) + f"<tr><td colspan='4'><b>סה\"כ (מ-calculate_nutrition)</b></td>"
                     f"<td><b>{s['draft_calories']:g}</b></td></tr></table>")

    if s["shopping_list"]:
        items = ", ".join(f"{i['name']} {i['qty']:g} {i['unit']}" for i in s["shopping_list"])
        parts.append(f"<div><b>רשימת קניות ({len(s['shopping_list'])} פריטים):</b> "
                     f"<span dir='ltr'>{html.escape(items)}</span></div>")
    if s["saved_path"]:
        parts.append(f"<div><b>נשמר בקובץ:</b> <span dir='ltr'>{html.escape(s['saved_path'])}</span></div>")

    if s["status"]:
        parts.append(f"<div><b>תשובת הסוכן:</b> <span dir='ltr'>{html.escape(s['answer'])}</span></div>")
    elif snap.tasks and snap.tasks[0].interrupts:
        q = snap.tasks[0].interrupts[0].value["question"]
        parts.append(f"<div><b>שאלת הסוכן:</b> <span dir='ltr'>{html.escape(q)}</span></div>")

    display(HTML(f"<div style='{STYLE}; border:1px solid #ccc; border-radius:8px; padding:10px; margin:8px 0'>"
                 + "".join(parts) + "</div>"))


def show_evaluation(res: dict, model_name: str):
    """The 12 evaluation cases as a readable table (from src.evaluate)."""
    from IPython.display import HTML, display
    rows = "".join(
        f"<tr><td>{r['n']}</td><td>{html.escape(r['name'])}</td><td>{html.escape(r['expected'])}</td>"
        f"<td style='color:{'#1a7f37' if r['passed'] else '#b35900'}'><b>{'עבר' if r['passed'] else 'נכשל'}</b></td>"
        f"<td dir='ltr' style='font-size:14px'>{html.escape(r['seen'])}</td></tr>" for r in res["rows"])
    verdict = "הושג" if res["metric_met"] else "לא הושג"
    display(HTML(f"<div style='{STYLE}'><h3 style='margin:4px 0'>מדד ההצלחה: {res['passed']} מתוך {res['total']}, "
                 f"{res['unapproved_saves']} שמירות בלי אישור ({verdict})</h3><div>מודל: {html.escape(model_name)}</div>"
                 "<table style='border-collapse:collapse;margin:6px 0' border='1' cellpadding='4'>"
                 "<tr><th>#</th><th>מקרה</th><th>צפוי</th><th>תוצאה</th><th>מה ראינו</th></tr>"
                 f"{rows}</table></div>"))
