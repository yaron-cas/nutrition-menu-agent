# סוכן תפריט תזונתי: אבן דרך 1

**מגישים:** ירון קסס ובר טפילצקי | קורס סוכני AI (62971), תשפ"ז סמסטר א'

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/yaron-cas/nutrition-menu-agent/blob/main/milestone1.ipynb)

סוכן שבונה תפריט יומי לפי יעד קלורי, העדפות ואלרגנים, רק ממתכונים שבמאגר מלאכותי של 40 מתכונים. כל מספר מגיע מכלי, ושמירה נעשית רק אחרי אישור של המשתמש.
באבן דרך 1: חמשת הכלים מההצעה עם חוזה ובדיקות, מצב וזיכרון עם הפרדה בין שיחות, השוואת הקשר מלא מול מצומצם, ולולאת סוכן עם עקבות.

## הרצה ב-Colab (הדרך שבה ההגשה נבדקת)
1. לוחצים על הכפתור **Open in Colab** למעלה.
2. **Runtime ← Run all**.
3. המחברת מורידה את המאגר, מתקינה את `requirements.txt`, מריצה את הבדיקות ומדגימה את הסוכן. אין צורך במפתח.

רשות: כדי להריץ גם את Gemini האמיתי, מוסיפים ב-Colab Secret בשם `GEMINI_API_KEY` ומפעילים Notebook access. המפתח לא נמצא במאגר.

## הרצה מקומית
```
git clone https://github.com/yaron-cas/nutrition-menu-agent.git
cd nutrition-menu-agent
pip install -r requirements.txt
pytest                         # כל הבדיקות, בלי מפתח ובלי שירות חיצוני
python -m src.compare          # השוואת הקשר מלא מול מצומצם
python -m src.make_traces      # יוצר מחדש את קבצי העקבות ב-docs/traces
```

## מבנה המאגר
| קובץ | מה יש בו |
|---|---|
| `src/tools.py` | חמשת הכלים, החוזים שלהם, `check` ו-`run_tool` (אימות, הרשאה, ניסיונות חוזרים) |
| `src/state.py` | סכמת המצב (`AgentState`), `apply_event`, `ThreadStore`, `build_context` |
| `src/agent.py` | לולאת הסוכן ומודל מדומה (`mock_model`) |
| `src/llm.py` | חיבור רשות ל-Gemini, רק כשיש מפתח |
| `src/compare.py` | השוואת היסטוריה מלאה מול הקשר מצומצם |
| `src/make_traces.py` | יוצר את קבצי העקבות |
| `tests/` | 41 בדיקות: כלים, מצב, לולאה |
| `data/recipes.json` | 40 מתכונים מלאכותיים (נתוני הדגמה בלבד) |
| `docs/milestone1.md` | מסמך התיעוד |
| `docs/ai_usage.md` | נספח שימוש ב-AI |
| `docs/traces/` | קבצי עקבות: הרצה תקינה, כשל זמני, ושירות שלא חוזר |
| `milestone1.ipynb` | מחברת Colab שמריצה את הכל |

## כלים מדומים
אין לנו שירות חיצוני אמיתי. כשלים מדומים דרך השדות `fail_next` ו-`delay` במחלקות האחסון (מסומנים MOCK בקוד). גם המודל בבדיקות מדומה (`mock_model`): הוא מחליט לפי כללים קבועים, כדי שהבדיקות יהיו צפויות ובלי עלות.
