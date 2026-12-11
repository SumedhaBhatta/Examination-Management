"""Plain-Python batch job logic. tasks.py wraps these functions as Celery tasks;
app.py can also call them directly as a fallback when Celery/Redis is not running."""
import csv
import json
import os
import smtplib
import time
import urllib.request
from datetime import date, datetime, timedelta
from email.mime.text import MIMEText

import config
import db


# ---------------------------------------------------------------- helpers
def send_mail(to, subject, html):
    """Send an HTML mail via SMTP. If SMTP is unreachable, save it to the outbox folder."""
    msg = MIMEText(html, "html")
    msg["Subject"], msg["From"], msg["To"] = subject, config.MAIL_FROM, to
    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=3) as s:
            s.send_message(msg)
        return "smtp"
    except Exception:
        os.makedirs(config.OUTBOX_DIR, exist_ok=True)
        name = "%d_%s.html" % (time.time() * 1000, "".join(c for c in to if c.isalnum()))
        with open(os.path.join(config.OUTBOX_DIR, name), "w", encoding="utf-8") as f:
            f.write("<!-- To: %s | Subject: %s -->\n%s" % (to, subject, html))
        return "outbox"


def chat(text):
    """Post to a Google Chat webhook (if configured)."""
    if not config.CHAT_WEBHOOK_URL:
        return False
    try:
        req = urllib.request.Request(
            config.CHAT_WEBHOOK_URL, data=json.dumps({"text": text}).encode(),
            headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5)
        return True
    except Exception:
        return False


def notify(conn, user_id, message, link=None):
    conn.execute("INSERT INTO notification(user_id,message,link) VALUES(?,?,?)",
                 (user_id, message, link))


# ---------------------------------------------------------------- (a) daily reminder
def daily_reminders():
    """Remind students about examinations scheduled for today / tomorrow."""
    conn = db.connect()
    d0 = date.today()
    days = (d0.isoformat(), (d0 + timedelta(days=1)).isoformat())
    rows = conn.execute("""
        SELECT u.id uid, u.name student, u.email, e.name exam, e.instructions,
               sl.date, sl.start_time, sl.end_time, sl.meeting_link, ex.name examiner
        FROM booking b JOIN user u ON u.id=b.student_id
        JOIN slot sl ON sl.id=b.slot_id JOIN exam e ON e.id=b.exam_id
        JOIN user ex ON ex.id=sl.examiner_id
        WHERE b.status='Booked' AND sl.date IN (?,?)""", days).fetchall()
    for r in rows:
        text = ("Hi %s, reminder for your examination '%s' on %s from %s to %s. Examiner: %s. "
                "Instructions: %s%s") % (
            r["student"], r["exam"], r["date"], r["start_time"], r["end_time"], r["examiner"],
            r["instructions"] or "Be on time and carry a valid ID.",
            (" Meeting link: " + r["meeting_link"]) if r["meeting_link"] else "")
        send_mail(r["email"], "Examination reminder: " + r["exam"], "<p>%s</p>" % text)
        chat(text)
        notify(conn, r["uid"], "Reminder: %s on %s %s" % (r["exam"], r["date"], r["start_time"]))
    conn.commit()
    conn.close()
    return len(rows)


# ---------------------------------------------------------------- (b) monthly report
def monthly_report(year=None, month=None):
    """Build the HTML report for a month (default: previous month) and mail it to the admin."""
    if not year or not month:
        last = date.today().replace(day=1) - timedelta(days=1)
        year, month = last.year, last.month
    start = date(year, month, 1).isoformat()
    ny, nm = (year + 1, 1) if month == 12 else (year, month + 1)
    end = date(ny, nm, 1).isoformat()

    conn = db.connect()
    one = lambda sql, a=(): conn.execute(sql, a).fetchone()[0]
    conducted = one("""SELECT COUNT(DISTINCT b.exam_id) FROM booking b JOIN slot sl ON sl.id=b.slot_id
                       WHERE b.status='Completed' AND sl.date>=? AND sl.date<?""", (start, end))
    evaluated = one("""SELECT COUNT(DISTINCT student_id) FROM evaluation
                       WHERE evaluation_date>=? AND evaluation_date<?""", (start, end))
    completed = one("""SELECT COUNT(*) FROM booking b JOIN slot sl ON sl.id=b.slot_id
                       WHERE b.status='Completed' AND sl.date>=? AND sl.date<?""", (start, end))
    pending = one("""SELECT COUNT(*) FROM booking b JOIN slot sl ON sl.id=b.slot_id
                     WHERE b.status='Booked' AND sl.date<?""", (end,))
    top = conn.execute("""SELECT u.name, COUNT(*) n FROM evaluation ev JOIN user u ON u.id=ev.examiner_id
                          WHERE ev.evaluation_date>=? AND ev.evaluation_date<?
                          GROUP BY u.id ORDER BY n DESC LIMIT 5""", (start, end)).fetchall()
    admins = [r["email"] for r in conn.execute("SELECT email FROM user WHERE role='admin'")]
    conn.close()

    rows = "".join("<tr><td>%s</td><td>%d</td></tr>" % (r["name"], r["n"]) for r in top) \
        or "<tr><td colspan='2'>No evaluations</td></tr>"
    html = """<html><body style="font-family:Arial,sans-serif">
    <h2>Monthly Examination Report - %04d-%02d</h2>
    <table border="1" cellpadding="6" cellspacing="0">
      <tr><td>Examinations conducted</td><td>%d</td></tr>
      <tr><td>Students evaluated</td><td>%d</td></tr>
      <tr><td>Completed bookings</td><td>%d</td></tr>
      <tr><td>Pending evaluations</td><td>%d</td></tr>
    </table>
    <h3>Most active examiners</h3>
    <table border="1" cellpadding="6" cellspacing="0"><tr><th>Examiner</th><th>Evaluations</th></tr>%s</table>
    </body></html>""" % (year, month, conducted, evaluated, completed, pending, rows)
    for a in admins:
        send_mail(a, "Monthly Examination Report %04d-%02d" % (year, month), html)
    return {"year": year, "month": month, "conducted": conducted, "evaluated": evaluated,
            "completed": completed, "pending": pending}


# ---------------------------------------------------------------- (c) CSV export
def export_history(student_id):
    """Write the student's examination history to CSV and raise an in-app alert when done."""
    conn = db.connect()
    rows = conn.execute("""
        SELECT b.student_id, e.name exam, c.name course, sl.date, sl.start_time, ex.name examiner,
               CASE WHEN e.results_published=1 THEN ev.total_marks END marks, b.status
        FROM booking b JOIN exam e ON e.id=b.exam_id JOIN course c ON c.id=e.course_id
        JOIN slot sl ON sl.id=b.slot_id JOIN user ex ON ex.id=sl.examiner_id
        LEFT JOIN evaluation ev ON ev.booking_id=b.id
        WHERE b.student_id=? ORDER BY sl.date""", (student_id,)).fetchall()
    os.makedirs(config.EXPORT_DIR, exist_ok=True)
    name = "history_%d_%s.csv" % (student_id, datetime.now().strftime("%Y%m%d%H%M%S"))
    with open(os.path.join(config.EXPORT_DIR, name), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Student ID", "Examination Name", "Course", "Examination Date",
                    "Examiner", "Marks Obtained", "Booking Status"])
        for r in rows:
            w.writerow([r["student_id"], r["exam"], r["course"], r["date"] + " " + r["start_time"],
                        r["examiner"], "" if r["marks"] is None else r["marks"], r["status"]])
    notify(conn, student_id, "Your examination history export is ready.", "/api/student/export/" + name)
    conn.commit()
    conn.close()
    return name


# ---------------------------------------------------------------- result publication mails
def result_emails(exam_id):
    conn = db.connect()
    rows = conn.execute("""
        SELECT u.id uid, u.name, u.email, e.name exam, ev.total_marks, e.max_marks
        FROM evaluation ev JOIN booking b ON b.id=ev.booking_id JOIN user u ON u.id=ev.student_id
        JOIN exam e ON e.id=b.exam_id WHERE b.exam_id=?""", (exam_id,)).fetchall()
    for r in rows:
        send_mail(r["email"], "Results published: " + r["exam"],
                  "<p>Hi %s, results for <b>%s</b> are published. Marks: %s / %s.</p>"
                  % (r["name"], r["exam"], r["total_marks"], r["max_marks"]))
        notify(conn, r["uid"], "Results published for " + r["exam"])
    conn.commit()
    conn.close()
    return len(rows)
