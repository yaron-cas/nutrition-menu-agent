# סוכן תפריט תזונתי: אבן דרך 2

**מגישים:** ירון קסס ובר טפילצקי | קורס סוכני AI (62971), תשפ"ז סמסטר א'

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/yaron-cas/nutrition-menu-agent/blob/main/milestone2.ipynb)

סוכן שבונה תפריט יומי לפי יעד קלורי, העדפות ואלרגנים, רק ממתכונים שבמאגר מלאכותי של 40 מתכונים. כל מספר מגיע מכלי, ושמירה נעשית רק אחרי אישור של המשתמש.

**אבן דרך 2 (הנוכחית):** הסוכן רץ כגרף ב-LangGraph (`src/graph.py`), עם קשתות מותנות, לולאת מודל–כלים, תקציב צעדים, עצירה לשאלה ולאישור (`interrupt`) ו-checkpointer לכל `thread_id`. התיעוד: `docs/milestone2.md`, דוח ההתקדמות: `docs/progress_report.md`.

**אבן דרך 1:** חמשת הכלים עם חוזה ובדיקות, מצב וזיכרון, והלולאה ב-Python רגיל (`src/agent.py`), שנשארת להשוואה. הגרסה שהוגשה: commit `0ad8555`.

## מחברת ההדגמה להצגה בכיתה
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/yaron-cas/nutrition-menu-agent/blob/main/presentation.ipynb)

`presentation.ipynb`: מציגה את ה-commit שרץ, סיכום הבדיקות, תרשים הגרף, ותרחישי ההדגמה (הצלחה, מידע חסר, כשל), ואת מדד ההצלחה על 12 מקרים עם קלט מוכן וסיכום קריא לכל מסלול. בלי מפתח API. העזרים להצגה ב-`src/demo.py` רק קוראים את ה-State ומדפיסים אותו.

## הרצה ב-Colab (הדרך שבה ההגשה נבדקת)
1. לוחצים על הכפתור **Open in Colab** למעלה.
2. **Runtime ← Run all**.
3. המחברת מורידה את המאגר, מתקינה את `requirements.txt` (כולל `langgraph==1.2.25`), מריצה את הבדיקות, מציירת את הגרף ומריצה את ארבעת המסלולים עם העקבות. אין צורך במפתח.

רשות: כדי להריץ גם את Gemini האמיתי, מוסיפים ב-Colab Secret בשם `GEMINI_API_KEY` ומפעילים Notebook access. המפתח לא נמצא במאגר.

## הרצה מקומית
```
git clone https://github.com/yaron-cas/nutrition-menu-agent.git
cd nutrition-menu-agent
pip install -r requirements.txt
pytest                         # כל הבדיקות, בלי מפתח ובלי שירות חיצוני
python -m src.evaluate         # מדד ההצלחה על 12 מקרי בדיקה, כותב docs/evaluation.md
python -m src.compare          # השוואת הקשר מלא מול מצומצם
python -m src.make_graph_traces   # עקבות הגרף ב-docs/traces/milestone2 ותרשים ב-docs/graph.mmd
python -m src.make_traces      # עקבות הלולאה של אבן דרך 1 ב-docs/traces
```

## מבנה המאגר
| קובץ | מה יש בו |
|---|---|
| `src/tools.py` | חמשת הכלים, החוזים שלהם, `check` ו-`run_tool` (אימות, הרשאה, ניסיונות חוזרים) |
| `src/state.py` | סכמת המצב (`AgentState`), `apply_event`, `ThreadStore`, `build_context` |
| `src/graph.py` | **הגרף ב-LangGraph**: State, צמתים, קשתות, `interrupt`, checkpointer (אבן דרך 2) |
| `src/make_graph_traces.py` | יוצר את קבצי העקבות של הגרף ואת התרשים |
| `src/agent.py` | הלולאה של אבן דרך 1 ומודל מדומה (`mock_model`), להשוואה |
| `src/llm.py` | חיבור רשות ל-Gemini, רק כשיש מפתח |
| `src/compare.py` | השוואת היסטוריה מלאה מול הקשר מצומצם |
| `src/make_traces.py` | יוצר את קבצי העקבות |
| `src/evaluate.py` | מדד ההצלחה מההצעה על 12 מקרי בדיקה |
| `docs/evaluation.md` | תוצאות 12 המקרים (נוצר מהרצה) |
| `tests/` | 59 בדיקות: כלים, מצב, לולאה, ו-`test_graph.py` לארבעת המסלולים של הגרף ולשער האישור |
| `data/recipes.json` | 40 מתכונים מלאכותיים (נתוני הדגמה בלבד) |
| `docs/milestone2.md` | תיעוד אבן דרך 2: תרשים, מסלולים, checkpointer, השוואה לשיעור 4 |
| `docs/progress_report.md` | דוח ההתקדמות |
| `docs/graph.mmd` | תרשים הגרף (Mermaid) |
| `docs/graph.png` | אותו תרשים כתמונה (גיבוי למחברת ההדגמה כשאין רשת) |
| `src/demo.py` | עזרי הדפסה למחברת ההדגמה |
| `presentation.ipynb` | **מחברת ההדגמה להצגה בכיתה** |
| `docs/milestone1.md` | תיעוד אבן דרך 1 |
| `docs/ai_usage.md` | נספח שימוש ב-AI |
| `docs/traces/milestone2/` | עקבות הגרף: קובץ לכל מסלול, והדגמת ה-checkpointer |
| `docs/traces/` | עקבות אבן דרך 1 |
| `milestone2.ipynb` | **מחברת Colab של אבן דרך 2** |
| `milestone1.ipynb` | המחברת של אבן דרך 1 (נשארת כדי שהקישור מההגשה הקודמת יעבוד) |

## כלים מדומים
אין לנו שירות חיצוני אמיתי. כשלים מדומים דרך השדות `fail_next` ו-`delay` במחלקות האחסון (מסומנים MOCK בקוד). גם המודל בבדיקות מדומה (`mock_model`, ובגרף `graph_mock_model`): הוא מחליט לפי כללים קבועים, כדי שהבדיקות יהיו צפויות ובלי עלות.
