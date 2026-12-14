# אבן דרך 2: הסוכן כגרף ב-LangGraph

**ירון קסס ובר טפילצקי** | סוכן תפריט תזונתי | קורס סוכני AI (62971)

הקוד: `src/graph.py`. הבדיקות: `tests/test_graph.py`. המחברת: `milestone2.ipynb`. העקבות: `docs/traces/milestone2/`.

## 1. תרשים הגרף
נוצר מהקוד עם `graph.get_graph().draw_mermaid()` (גם בקובץ `docs/graph.mmd`). קו רציף הוא קשת קבועה, וקו מקווקו הוא קשת מותנית, והתווית שלו היא האירוע.

```mermaid
graph TD;
	__start__([<p>__start__</p>]):::first
	agent(agent)
	tools(tools)
	ask_user(ask_user)
	await_approval(await_approval)
	respond(respond)
	failed(failed)
	stopped_budget(stopped_budget)
	__end__([<p>__end__</p>]):::last
	__start__ --> agent;
	agent -. &nbsp;ASK_USER&nbsp; .-> ask_user;
	agent -. &nbsp;NEEDS_APPROVAL&nbsp; .-> await_approval;
	agent -. &nbsp;FAILED&nbsp; .-> failed;
	agent -. &nbsp;ANSWER&nbsp; .-> respond;
	agent -. &nbsp;BUDGET_EXHAUSTED&nbsp; .-> stopped_budget;
	agent -. &nbsp;TOOL_CALL&nbsp; .-> tools;
	ask_user --> agent;
	await_approval -. &nbsp;APPROVED&nbsp; .-> agent;
	await_approval -. &nbsp;REJECTED&nbsp; .-> respond;
	tools -. &nbsp;TOOL_FAILED&nbsp; .-> agent;
	tools -. &nbsp;NEEDS_APPROVAL&nbsp; .-> await_approval;
	tools -. &nbsp;BUDGET_EXHAUSTED&nbsp; .-> stopped_budget;
	failed --> __end__;
	respond --> __end__;
	stopped_budget --> __end__;
	tools -. &nbsp;TOOL_RETRY&nbsp; .-> tools;
```

## 2. מבנה הגרף
**State** (`TypedDict`). אותם שדות כמו `AgentState` מאבן דרך 1, ועוד שדות של הגרף:

| שדה | Reducer | למה |
|---|---|---|
| `messages`, `results`, `trace` | `operator.add` | רשימות שרק גדלות. כל צומת מחזיר רק את הפריט החדש |
| `found` | `merge_dict` | כל חיפוש מוסיף ארוחה אחת (בוקר/צהריים/ערב) ולא מוחק את הקודמות |
| `target_calories`, `tags`, `exclude_allergens`, `draft_menu`, `draft_calories`, `shopping_list`, `prefs_saved`, `approved`, `saved_path`, `last_error` | בלי (דריסה) | ערך אחד עדכני |
| `pending`, `attempts` | בלי | הקריאה לכלי שהמודל ביקש, וכמה ניסיונות היו לה |
| `step`, `max_steps` | בלי | תקציב הצעדים (15) |
| `event`, `status`, `question`, `answer` | בלי | האירוע שהצומת האחרון החליט, איך הריצה נגמרה, ומה מוצג למשתמש |

`thread_id` ו-`user_id` לא נמצאים ב-State. הם מגיעים מ-`config` של ההרצה (מהסשן), ולכן המודל לא יכול לשנות אותם.

**צמתים לפי תפקיד:**

| צומת | תפקיד |
|---|---|
| `agent` | בודק תקציב, ואז המודל מחליט על הצעד הבא (מדומה, או Gemini). הקוד רק הופך את ההחלטה לאירוע |
| `tools` | בודק תקציב ואישור, ומריץ ניסיון אחד של הכלי דרך `run_tool` מאבן דרך 1 (אימות קלט והרשאות) |
| `ask_user` | `interrupt` עם שאלת הבהרה. התשובה נכנסת ל-`messages` |
| `await_approval` | `interrupt` עם התפריט. רק כאן `approved` יכול להפוך ל-True |
| `respond` | תשובה סופית, `status = DONE` |
| `failed`, `stopped_budget` | צמתי סיום: כלי שלא חזר, או תקציב שנגמר |

כל חמשת הכלים מההצעה רצים בגרף: `search_recipes`, `calculate_nutrition`, `save_menu` (רק אחרי אישור), `build_shopping_list` (אחרי השמירה), ו-`save_preferences` (כשהמשתמש מבקש לזכור). הבדיקה `test_graph_has_every_route_and_all_tools_are_used` מוודאת את זה.

## 3. זרימת בקרה
- **קשתות מותנות**: `by_event` קורא את האירוע, ושלוש מפות נתיבים (`AFTER_AGENT`, `AFTER_TOOLS`, `AFTER_APPROVAL`) אומרות לאן ממשיכים. הצמתים לא יודעים לאן הם מובילים.
- **לולאת מודל–כלים**: `agent → tools → agent`, עד שהמודל שואל, מבקש אישור או עונה.
- **ניסיון חוזר**: שגיאה זמנית מחזירה ל-`tools` (`TOOL_RETRY`), עם המתנה שגדלה, עד 3 ניסיונות. אחר כך `TOOL_FAILED`: המודל רואה את השגיאה ומסיים בהודעה מסודרת.
- **תקציב צעדים**: כל ניסיון להריץ כלי הוא צעד, גם ניסיון שנכשל (כמו במחברת של שיעור 5). `agent` ו-`tools` בודקים קודם כול `step >= max_steps`, ואז `BUDGET_EXHAUSTED` מוביל ל-`stopped_budget`.
- **תנאי סיום**: `DONE`, `FAILED` או `STOPPED_BUDGET`, או עצירה זמנית ב-`interrupt` (שאלה או אישור). `recursion_limit` של LangGraph נשאר רק רשת ביטחון, ויש לזה בדיקה.
- **שער אישור בקוד**: אם המודל מבקש `save_menu` בלי אישור, הצומת `tools` לא מריץ אותו ושולח ל-`await_approval` (`test_save_without_approval_is_stopped_in_code`).

## 4. ארבעת המסלולים
כולם רצים עם מודל מדומה, בלי מפתח, בפקודה `pytest`.

| מסלול | מה קורה | בדיקה | קובץ עקבות |
|---|---|---|---|
| הצלחה | 3 חיפושים, חישוב, עצירה לאישור. אחרי `Command(resume=True)`: שמירה ורשימת קניות | `test_success_path_pauses_for_approval_then_saves_once` | `success.jsonl` |
| מידע חסר | "תבנה לי תפריט בריא": עצירה ב-`ask_user` בלי שום כלי. אחרי `Command(resume="2000 קלוריות")` ממשיך באותו `thread_id` | `test_missing_info_path_interrupts_and_resumes` | `missing_info.jsonl` |
| כשל זמני | המאגר נכשל פעמיים (מדומה) והניסיון השלישי מצליח. אם הוא לא חוזר: 3 ניסיונות וסיום `FAILED` מבוקר | `test_transient_failure_is_retried_then_succeeds`, `test_permanent_outage_ends_in_a_controlled_way` | `transient_failure.jsonl`, `transient_failure_controlled_end.jsonl` |
| מיצוי תקציב | כלי שנכשל תמיד עם תקציב 2: נעצר ב-`STOPPED_BUDGET` אחרי 2 צעדים. ומודל "תקוע" שמחפש בלי סוף נעצר אחרי 15 | `test_budget_exhaustion_path`, `test_budget_stops_a_model_that_never_finishes` | `budget_exhausted.jsonl` |

כל שורה בקובץ עקבות היא צומת אחד שרץ (מ-`stream_mode="updates"`): שם הצומת, האירוע, ואילו שדות במצב הוא שינה. הקבצים נוצרים מחדש ב-`python -m src.make_graph_traces`.

## 5. checkpointer, עצירה וחידוש
הגרף מקומפל עם `InMemorySaver`, וכל הרצה מקבלת `thread_id`. ב-`checkpointer_demo.jsonl` ובמחברת: שיחה `thread-a` נעצרת ומחכה ליעד קלורי, בזמן הזה שיחה `thread-b` (טבעוני, 2,200) רצה עד האישור, ואז `thread-a` ממשיכה עם `Command(resume="1800 calories")`. בסוף לכל שיחה יעד, תגיות והודעות משלה, ו-`get_state_history` מראה את נקודות השמירה של `thread-a`. הבדיקה: `test_two_threads_do_not_mix`. העדפות שנשמרו ב-`save_preferences` עוברות לשיחה חדשה של אותו משתמש בלבד (`test_preferences_are_saved_and_used_in_a_new_thread`).

## 6. השוואה למימוש משיעור 4
המימוש הקודם (`src/agent.py`, אבן דרך 1) הוא לולאת `while` אחת ב-Python עם `if` לכל החלטה, כמו מכונת המצבים משיעור 4. **מה השתנה:** ההחלטות עצמן לא השתנו (אותו מודל, אותו `build_context`, אותו `run_tool`), אבל כל ענף של ה-`if` הפך לצומת, והמעברים עברו למפות נתיבים. אישור אנושי עבר מפונקציית `approve` שנקראת באמצע הלולאה ל-`interrupt`, והניסיונות החוזרים עברו מתוך `run_tool` לקשת `TOOL_RETRY` בגרף, כך שהם נראים בעקבות ונספרים בתקציב. **מה התפשט:** עצירה וחידוש באמת (גם אחרי זמן, עם checkpoint), הפרדה בין שיחות דרך `thread_id` במקום `ThreadStore`, ועקבות שנרשמים מעצמם (`traced` ו-`stream`). קל גם לבדוק מסלול אחד, כי רואים בדיוק באיזה צומת הריצה עצרה. **מה התעקב:** צריך לזכור ש-reducer מחבר (אם צומת מחזיר את כל הרשימה מקבלים כפילויות), שהמצב חייב להיות מילונים פשוטים כדי שה-checkpoint ישמור אותו, שצומת עם `interrupt` רץ מההתחלה כשממשיכים (ולכן אין בו פעולה לפני ה-`interrupt`), ושצריך להעביר `user_id` דרך `config`. גם המשמעות של "צעד" השתנתה: באבן דרך 1 ספרנו החלטות של המודל, ועכשיו ניסיונות להריץ כלי, כמו במחברת של שיעור 5.

## 7. מגבלות ידועות
- תפריט ליום אחד. בהצעה תכננו שבוע (ראו דוח ההתקדמות).
- `InMemorySaver` שומר בזיכרון בלבד. כשמפעילים מחדש את Colab השיחות נעלמות.
- המודל בבדיקות מדומה ומזהה בקשות לפי מילות מפתח. עם Gemini התוצאה לא דטרמיניסטית, ולכן הוא לא בבדיקות.
