# Examination Management Portal (EMP)
IITM BS - Modern Application Development II project

**Stack (only the allowed ones):** Flask (API) · Vue 3 via CDN (UI) · Bootstrap 5 · SQLite · Redis (cache) · Redis + Celery (batch jobs). Chart.js is used for the optional analytics charts.
Jinja2 is used **only** for the entry-point page (`templates/index.html`); the whole UI is Vue.
Tokens are signed with `itsdangerous` (ships with Flask), passwords hashed with Werkzeug - no extra libraries.

## Folder structure
```
emp_project/
├── README.md
├── REPORT.md                 # project report (convert to PDF, max 5 pages)
└── backend/
    ├── app.py                # Flask REST API (all roles) + RBAC
    ├── db.py                 # SQLite schema (created in code) + single admin seed
    ├── cache.py              # Redis cache helper (with expiry)
    ├── jobs.py               # batch-job logic (reminders, monthly report, CSV export)
    ├── tasks.py              # Celery app, tasks and beat schedule
    ├── seed.py               # optional demo data
    ├── config.py
    ├── requirements.txt
    ├── templates/index.html  # Jinja2 entry point + Vue templates
    └── static/app.js         # Vue 3 application
```

## Run locally
Prerequisites: Python 3.10+, Redis server running on `localhost:6379`.

```bash
cd backend
python -m venv venv && source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python seed.py            # optional demo data
python app.py             # http://localhost:5000   (DB + admin are created on start-up)
```
Batch jobs (two more terminals, inside `backend/`, venv active):
```bash
celery -A tasks worker -l info          # on Windows add:  -P solo
celery -A tasks beat -l info
```
Mail: run a local SMTP sink such as MailHog (`localhost:1025`). If no SMTP server is reachable, every e-mail is saved as an HTML file in `backend/outbox/` so the demo still works. Optional Google Chat reminders: `export CHAT_WEBHOOK_URL=<webhook>`.
If Celery/Redis is not running, the API runs jobs inline (so the app never breaks during a demo) - start the worker to show the real async behaviour.
(Browser needs internet once for the Bootstrap / Vue / Chart.js CDN files.)

## Logins
| Role | Email | Password |
|---|---|---|
| Admin (created programmatically) | admin@emp.com | admin123 |
| Examiner (after `seed.py`) | examiner1@emp.com | examiner123 |
| Student (after `seed.py`) | student1@emp.com | student123 |

## Demo flow (matches the rules)
1. **Admin**: course → examination (dates) → assign examiners → rubric → *Open slot creation*.
2. **Examiner**: *Slots* → create slot (only allowed while status = Slot Creation and inside the date window).
3. **Admin**: *Open student booking* (needs ≥1 rubric and ≥1 slot).
4. **Student**: *Exams → Slots → Book* (one booking per exam, no overbooking, slot turns **Full** automatically); cancel until the booking end date.
5. **Examiner**: *Evaluations* → rubric marks + remarks → *Mark my slots completed*.
6. **Admin**: *Publish results* → student sees marks, feedback, scorecard; e-mail + alert sent.
7. Student **Export history (CSV)** → Celery job → alert with download link. Admin **Send monthly report now**.
