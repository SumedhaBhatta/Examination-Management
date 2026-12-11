"""Examination Management Portal - Flask REST API.

Run:  python app.py   (http://localhost:5000)
"""
import functools
import os
import re
import sqlite3
from datetime import date, datetime

from flask import Flask, g, jsonify, render_template, request, send_from_directory
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

import cache
import config
import db
import jobs

app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
serializer = URLSafeTimedSerializer(config.SECRET_KEY)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EXAM_TYPES = ("Viva", "Practical", "Project Demo", "Assessment")
EXAM_STATUS = ("Draft", "Slot Creation", "Booking Open", "Closed", "Completed")


# ================================================================ infrastructure
class ApiError(Exception):
    def __init__(self, msg, code=400):
        self.msg, self.code = msg, code


@app.errorhandler(ApiError)
def _api_error(e):
    return jsonify(error=e.msg), e.code


@app.errorhandler(sqlite3.IntegrityError)
def _integrity(e):
    return jsonify(error="Operation conflicts with existing data (duplicate or in use)."), 409


@app.errorhandler(404)
def _404(e):
    return jsonify(error="Not found"), 404


def conn():
    if "db" not in g:
        g.db = db.connect()
    return g.db


@app.teardown_appcontext
def _close(exc):
    d = g.pop("db", None)
    if d is not None:
        d.close()


def rows(sql, a=()):
    return [dict(r) for r in conn().execute(sql, a).fetchall()]


def one(sql, a=()):
    r = conn().execute(sql, a).fetchone()
    return dict(r) if r else None


def run(sql, a=()):
    cur = conn().execute(sql, a)
    conn().commit()
    return cur.lastrowid


def today():
    return date.today().isoformat()


def body():
    return request.get_json(silent=True) or {}


def s(d, key):
    return str(d.get(key) if d.get(key) is not None else "").strip()


def req(d, *fields):
    for f in fields:
        if d.get(f) is None or str(d.get(f)).strip() == "":
            raise ApiError("%s is required" % f.replace("_", " "))


def num(v, label, minimum=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ApiError("%s must be a number" % label)
    if minimum is not None and x < minimum:
        raise ApiError("%s must be at least %s" % (label, minimum))
    return x


def is_date(v):
    try:
        datetime.strptime(str(v), "%Y-%m-%d")
        return True
    except ValueError:
        return False


def is_time(v):
    try:
        datetime.strptime(str(v), "%H:%M")
        return True
    except ValueError:
        return False


def notify(uid, msg, link=None):
    run("INSERT INTO notification(user_id,message,link) VALUES(?,?,?)", (uid, msg, link))


def cached(key, fn):
    v = cache.get(key)
    if v is not None:
        g.cache = "HIT"
        return v
    v = fn()
    cache.put(key, v, config.CACHE_TTL)
    g.cache = "MISS"
    return v


def dispatch(task_name, fn, *args):
    """Run a batch job through Celery; fall back to inline execution if the broker is down."""
    try:
        if not cache.port_open(config.CELERY_BROKER):
            raise ConnectionError("Redis broker not reachable")
        import tasks
        getattr(tasks, task_name).apply_async(args=args, retry=False)
        return "queued"
    except Exception as e:  # celery missing / redis down
        app.logger.warning("Celery unavailable (%s) - running job inline", e)
        fn(*args)
        return "done"


@app.after_request
def _after(resp):
    if hasattr(g, "cache"):
        resp.headers["X-Cache"] = g.cache
    # any successful write invalidates the cache
    if request.method != "GET" and request.path.startswith("/api/") and resp.status_code < 400:
        cache.clear()
    return resp


def public(u):
    return {k: u[k] for k in ("id", "name", "email", "role", "contact", "department", "status")}


def auth(*roles):
    """Token authentication + role based access control."""
    def deco(f):
        @functools.wraps(f)
        def wrapper(*a, **k):
            h = request.headers.get("Authorization", "")
            if not h.startswith("Bearer "):
                raise ApiError("Login required", 401)
            try:
                data = serializer.loads(h[7:], max_age=config.TOKEN_AGE)
            except BadSignature:
                raise ApiError("Invalid or expired token", 401)
            u = one("SELECT * FROM user WHERE id=?", (data["id"],))
            if not u or u["status"] != "Active":
                raise ApiError("Account inactive", 403)
            if roles and u["role"] not in roles:
                raise ApiError("Forbidden", 403)
            g.user = public(u)
            return f(*a, **k)
        return wrapper
    return deco


# ================================================================ entry point
@app.get("/")
def index():
    return render_template("index.html")


# ================================================================ auth / profile
@app.post("/api/auth/register")
def register():
    d = body()
    req(d, "name", "email", "password")
    email = s(d, "email").lower()
    if not EMAIL_RE.match(email):
        raise ApiError("Invalid email address")
    if len(s(d, "password")) < 6:
        raise ApiError("Password must be at least 6 characters")
    if one("SELECT 1 FROM user WHERE email=?", (email,)):
        raise ApiError("Email already registered", 409)
    run("INSERT INTO user(name,email,password_hash,role,contact,department) VALUES(?,?,?,?,?,?)",
        (s(d, "name"), email, generate_password_hash(s(d, "password")), "student",
         s(d, "contact"), s(d, "department")))
    return jsonify(message="Registered successfully. Please log in."), 201


@app.post("/api/auth/login")
def login():
    d = body()
    req(d, "email", "password")
    u = one("SELECT * FROM user WHERE email=?", (s(d, "email").lower(),))
    if not u or not check_password_hash(u["password_hash"], d["password"]):
        raise ApiError("Invalid email or password", 401)
    if u["status"] != "Active":
        raise ApiError("Account is inactive", 403)
    return jsonify(token=serializer.dumps({"id": u["id"]}), user=public(u))


@app.get("/api/me")
@auth()
def me():
    return jsonify(g.user)


@app.put("/api/me")
@auth()
def update_me():
    d = body()
    req(d, "name")
    run("UPDATE user SET name=?, contact=?, department=? WHERE id=?",
        (s(d, "name"), s(d, "contact"), s(d, "department"), g.user["id"]))
    if s(d, "password"):
        if len(s(d, "password")) < 6:
            raise ApiError("Password must be at least 6 characters")
        run("UPDATE user SET password_hash=? WHERE id=?",
            (generate_password_hash(s(d, "password")), g.user["id"]))
    return jsonify(one("SELECT id,name,email,role,contact,department,status FROM user WHERE id=?",
                       (g.user["id"],)))


@app.get("/api/notifications")
@auth()
def notifications():
    return jsonify(rows("SELECT * FROM notification WHERE user_id=? ORDER BY id DESC LIMIT 20",
                        (g.user["id"],)))


@app.post("/api/notifications/read")
@auth()
def notifications_read():
    run("UPDATE notification SET is_read=1 WHERE user_id=?", (g.user["id"],))
    return jsonify(message="ok")


# ================================================================ courses (admin CRUD)
@app.get("/api/courses")
@auth()
def courses():
    return jsonify(rows("SELECT * FROM course ORDER BY code"))


def course_payload(d):
    req(d, "code", "name")
    status = s(d, "status") or "Active"
    if status not in ("Active", "Inactive"):
        raise ApiError("Invalid status")
    return s(d, "code").upper(), s(d, "name"), s(d, "description"), status


@app.post("/api/courses")
@auth("admin")
def course_create():
    c = course_payload(body())
    cid = run("INSERT INTO course(code,name,description,status) VALUES(?,?,?,?)", c)
    return jsonify(id=cid), 201


@app.put("/api/courses/<int:cid>")
@auth("admin")
def course_update(cid):
    c = course_payload(body())
    run("UPDATE course SET code=?,name=?,description=?,status=? WHERE id=?", c + (cid,))
    return jsonify(message="Course updated")


@app.delete("/api/courses/<int:cid>")
@auth("admin")
def course_delete(cid):
    if one("SELECT 1 FROM exam WHERE course_id=?", (cid,)):
        raise ApiError("Course has examinations; mark it Inactive instead", 409)
    run("DELETE FROM course WHERE id=?", (cid,))
    return jsonify(message="Course deleted")


# ================================================================ examinations
def exam_payload(d):
    req(d, "course_id", "name", "type", "duration", "max_marks",
        "slot_create_start", "slot_create_end", "book_start", "book_end")
    if d["type"] not in EXAM_TYPES:
        raise ApiError("Invalid examination type")
    for k in ("slot_create_start", "slot_create_end", "book_start", "book_end"):
        if not is_date(d[k]):
            raise ApiError("%s must be a valid date (YYYY-MM-DD)" % k)
    if d["slot_create_start"] > d["slot_create_end"] or d["book_start"] > d["book_end"]:
        raise ApiError("Start date cannot be after end date")
    if not one("SELECT 1 FROM course WHERE id=?", (d["course_id"],)):
        raise ApiError("Course not found", 404)
    return (d["course_id"], s(d, "name"), d["type"], int(num(d["duration"], "Duration", 1)),
            num(d["max_marks"], "Maximum marks", 1), d["slot_create_start"], d["slot_create_end"],
            d["book_start"], d["book_end"], s(d, "instructions"))


EXAM_SQL = """
SELECT e.*, c.code course_code, c.name course_name,
  (SELECT group_concat(u.name, ', ') FROM exam_examiner x JOIN user u ON u.id=x.examiner_id
     WHERE x.exam_id=e.id) examiners,
  (SELECT group_concat(x.examiner_id) FROM exam_examiner x WHERE x.exam_id=e.id) examiner_ids,
  (SELECT COALESCE(SUM(available),0) FROM slot WHERE exam_id=e.id AND status='Available') seats_available,
  (SELECT COUNT(*) FROM slot WHERE exam_id=e.id AND status!='Cancelled') slot_count,
  (SELECT COUNT(*) FROM rubric WHERE exam_id=e.id) rubric_count
FROM exam e JOIN course c ON c.id=e.course_id"""


@app.get("/api/exams")
@auth("admin", "student")
def exams():
    scope = "all" if g.user["role"] == "admin" else "pub"

    def load():
        where, a = [], []
        if scope == "pub":
            where.append("e.status != 'Draft'")
        q = request.args.get("q", "").strip()
        if q:
            where.append("(e.name LIKE ? OR c.name LIKE ? OR c.code LIKE ?)")
            a += ["%" + q + "%"] * 3
        for col, arg in (("e.type", "type"), ("e.status", "status"), ("e.course_id", "course_id")):
            if request.args.get(arg):
                where.append(col + "=?")
                a.append(request.args[arg])
        sql = EXAM_SQL + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY e.id DESC"
        out = rows(sql, a)
        for e in out:
            e["examiner_ids"] = [int(i) for i in (e["examiner_ids"] or "").split(",") if i]
        return out
    return jsonify(cached("emp:exams:%s:%s" % (scope, request.query_string.decode()), load))


@app.post("/api/exams")
@auth("admin")
def exam_create():
    p = exam_payload(body())
    eid = run("""INSERT INTO exam(course_id,name,type,duration,max_marks,slot_create_start,
                 slot_create_end,book_start,book_end,instructions) VALUES(?,?,?,?,?,?,?,?,?,?)""", p)
    return jsonify(id=eid), 201


@app.put("/api/exams/<int:eid>")
@auth("admin")
def exam_update(eid):
    p = exam_payload(body())
    run("""UPDATE exam SET course_id=?,name=?,type=?,duration=?,max_marks=?,slot_create_start=?,
           slot_create_end=?,book_start=?,book_end=?,instructions=? WHERE id=?""", p + (eid,))
    return jsonify(message="Examination updated")


@app.delete("/api/exams/<int:eid>")
@auth("admin")
def exam_delete(eid):
    if one("SELECT 1 FROM slot WHERE exam_id=?", (eid,)):
        raise ApiError("Examination has slots; it cannot be deleted", 409)
    run("DELETE FROM rubric WHERE exam_id=?", (eid,))
    run("DELETE FROM exam_examiner WHERE exam_id=?", (eid,))
    run("DELETE FROM exam WHERE id=?", (eid,))
    return jsonify(message="Examination deleted")


@app.post("/api/exams/<int:eid>/status")
@auth("admin")
def exam_status(eid):
    """Admin timeline control: open/close slot creation and booking."""
    st = s(body(), "status")
    if st not in EXAM_STATUS:
        raise ApiError("Invalid status")
    if not one("SELECT 1 FROM exam WHERE id=?", (eid,)):
        raise ApiError("Examination not found", 404)
    if st == "Slot Creation" and not one("SELECT 1 FROM exam_examiner WHERE exam_id=?", (eid,)):
        raise ApiError("Assign at least one examiner before opening slot creation")
    if st == "Booking Open":
        if not one("SELECT 1 FROM rubric WHERE exam_id=?", (eid,)):
            raise ApiError("Create at least one rubric criterion before opening booking")
        if not one("SELECT 1 FROM slot WHERE exam_id=? AND status='Available'", (eid,)):
            raise ApiError("No available slots exist for this examination")
    run("UPDATE exam SET status=? WHERE id=?", (st, eid))
    return jsonify(message="Status set to " + st)


@app.put("/api/exams/<int:eid>/examiners")
@auth("admin")
def exam_assign(eid):
    ids = [int(i) for i in body().get("examiner_ids", [])]
    for i in ids:
        if not one("SELECT 1 FROM user WHERE id=? AND role='examiner' AND status='Active'", (i,)):
            raise ApiError("Examiner %s not found or inactive" % i, 404)
    removed = [r["examiner_id"] for r in rows("SELECT examiner_id FROM exam_examiner WHERE exam_id=?", (eid,))
               if r["examiner_id"] not in ids]
    for r in removed:
        if one("SELECT 1 FROM slot WHERE exam_id=? AND examiner_id=? AND status!='Cancelled'", (eid, r)):
            raise ApiError("An examiner being removed still has slots; reassign those slots first", 409)
    run("DELETE FROM exam_examiner WHERE exam_id=?", (eid,))
    for i in ids:
        run("INSERT INTO exam_examiner(exam_id,examiner_id) VALUES(?,?)", (eid, i))
    return jsonify(message="Examiners assigned")


@app.post("/api/exams/<int:eid>/publish")
@auth("admin")
def exam_publish(eid):
    if not one("SELECT 1 FROM evaluation ev JOIN booking b ON b.id=ev.booking_id WHERE b.exam_id=?", (eid,)):
        raise ApiError("No evaluations to publish yet")
    pending = one("SELECT COUNT(*) c FROM booking b WHERE exam_id=? AND status='Booked' "
                  "AND NOT EXISTS(SELECT 1 FROM evaluation WHERE booking_id=b.id)", (eid,))["c"]
    run("UPDATE exam SET results_published=1 WHERE id=?", (eid,))
    state = dispatch("result_emails_task", jobs.result_emails, eid)
    return jsonify(message="Results published (%d evaluations still pending). Emails %s." % (pending, state))


def visible_exam(eid):
    e = one("SELECT * FROM exam WHERE id=?", (eid,))
    if not e or (e["status"] == "Draft" and g.user["role"] == "student"):
        raise ApiError("Examination not found", 404)
    return e


# ---- rubrics
def rubric_locked(eid):
    return one("""SELECT 1 FROM evaluation_score s JOIN rubric r ON r.id=s.rubric_id
                  WHERE r.exam_id=?""", (eid,))


def rubric_payload(d):
    req(d, "criterion", "max_marks", "weightage")
    return (s(d, "criterion"), num(d["max_marks"], "Maximum marks", 0.01),
            num(d["weightage"], "Weightage", 0.01), s(d, "description"))


@app.get("/api/exams/<int:eid>/rubrics")
@auth()
def rubrics(eid):
    visible_exam(eid)
    return jsonify(cached("emp:rubrics:%d" % eid,
                          lambda: rows("SELECT * FROM rubric WHERE exam_id=? ORDER BY id", (eid,))))


@app.post("/api/exams/<int:eid>/rubrics")
@auth("admin")
def rubric_create(eid):
    visible_exam(eid)
    if rubric_locked(eid):
        raise ApiError("Evaluations already exist; rubric is locked", 409)
    rid = run("INSERT INTO rubric(exam_id,criterion,max_marks,weightage,description) VALUES(?,?,?,?,?)",
              (eid,) + rubric_payload(body()))
    return jsonify(id=rid), 201


@app.put("/api/rubrics/<int:rid>")
@auth("admin")
def rubric_update(rid):
    r = one("SELECT * FROM rubric WHERE id=?", (rid,))
    if not r:
        raise ApiError("Rubric not found", 404)
    if rubric_locked(r["exam_id"]):
        raise ApiError("Evaluations already exist; rubric is locked", 409)
    run("UPDATE rubric SET criterion=?,max_marks=?,weightage=?,description=? WHERE id=?",
        rubric_payload(body()) + (rid,))
    return jsonify(message="Rubric updated")


@app.delete("/api/rubrics/<int:rid>")
@auth("admin")
def rubric_delete(rid):
    r = one("SELECT * FROM rubric WHERE id=?", (rid,))
    if not r:
        raise ApiError("Rubric not found", 404)
    if rubric_locked(r["exam_id"]):
        raise ApiError("Evaluations already exist; rubric is locked", 409)
    run("DELETE FROM rubric WHERE id=?", (rid,))
    return jsonify(message="Rubric deleted")


# ---- schedule (slots of an exam)
@app.get("/api/exams/<int:eid>/slots")
@auth()
def exam_slots(eid):
    visible_exam(eid)
    return jsonify(cached("emp:slots:%d" % eid, lambda: rows(
        """SELECT sl.*, u.name examiner FROM slot sl JOIN user u ON u.id=sl.examiner_id
           WHERE sl.exam_id=? AND sl.status!='Cancelled' ORDER BY sl.date, sl.start_time""", (eid,))))


# ================================================================ slot helpers
def refresh_slot(sid):
    """Recompute available seats / status from the bookings (single source of truth)."""
    sl = one("SELECT capacity,status FROM slot WHERE id=?", (sid,))
    if not sl or sl["status"] in ("Cancelled", "Completed"):
        return
    n = one("SELECT COUNT(*) c FROM booking WHERE slot_id=? AND status IN ('Booked','Completed')", (sid,))["c"]
    avail = max(sl["capacity"] - n, 0)
    run("UPDATE slot SET available=?, status=? WHERE id=?",
        (avail, "Full" if avail == 0 else "Available", sid))


def slot_conflict(examiner_id, d, st, et, exclude=0):
    return one("""SELECT 1 FROM slot WHERE examiner_id=? AND date=? AND status!='Cancelled'
                  AND start_time<? AND end_time>? AND id!=?""", (examiner_id, d, et, st, exclude))


def slot_payload(d):
    req(d, "date", "start_time", "end_time", "capacity")
    if not is_date(d["date"]) or not is_time(d["start_time"]) or not is_time(d["end_time"]):
        raise ApiError("Invalid date or time")
    if d["start_time"] >= d["end_time"]:
        raise ApiError("End time must be after start time")
    if d["date"] < today():
        raise ApiError("Slot date cannot be in the past")
    cap = int(num(d["capacity"], "Capacity", 1))
    return d["date"], d["start_time"], d["end_time"], cap, s(d, "meeting_link")


# ================================================================ ADMIN
@app.get("/api/admin/stats")
@auth("admin")
def admin_stats():
    c = lambda t, w="1": one("SELECT COUNT(*) c FROM %s WHERE %s" % (t, w))["c"]
    return jsonify(
        courses=c("course"), exams=c("exam"), students=c("user", "role='student'"),
        examiners=c("user", "role='examiner'"), slots=c("slot", "status!='Cancelled'"),
        bookings=c("booking", "status!='Cancelled'"),
        popular_exams=rows("""SELECT e.name, COUNT(b.id) n FROM exam e JOIN booking b ON b.exam_id=e.id
                              WHERE b.status!='Cancelled' GROUP BY e.id ORDER BY n DESC LIMIT 6"""),
        examiner_workload=rows("""SELECT u.name, COUNT(b.id) n FROM booking b JOIN slot sl ON sl.id=b.slot_id
                                  JOIN user u ON u.id=sl.examiner_id WHERE b.status!='Cancelled'
                                  GROUP BY u.id ORDER BY n DESC LIMIT 6"""),
        booking_trend=rows("""SELECT substr(booking_date,1,10) d, COUNT(*) n FROM booking
                              GROUP BY d ORDER BY d DESC LIMIT 14"""))


@app.get("/api/admin/examiners")
@auth("admin")
def examiners_list():
    q = "%" + request.args.get("q", "").strip() + "%"
    return jsonify(rows("""SELECT id,name,email,contact,department,status FROM user WHERE role='examiner'
                           AND (name LIKE ? OR email LIKE ? OR department LIKE ?) ORDER BY name""", (q, q, q)))


@app.post("/api/admin/examiners")
@auth("admin")
def examiner_create():
    d = body()
    req(d, "name", "email", "password")
    email = s(d, "email").lower()
    if not EMAIL_RE.match(email):
        raise ApiError("Invalid email address")
    if len(s(d, "password")) < 6:
        raise ApiError("Password must be at least 6 characters")
    if one("SELECT 1 FROM user WHERE email=?", (email,)):
        raise ApiError("Email already registered", 409)
    uid = run("INSERT INTO user(name,email,password_hash,role,contact,department) VALUES(?,?,?,?,?,?)",
              (s(d, "name"), email, generate_password_hash(s(d, "password")), "examiner",
               s(d, "contact"), s(d, "department")))
    return jsonify(id=uid), 201


@app.put("/api/admin/examiners/<int:uid>")
@auth("admin")
def examiner_update(uid):
    d = body()
    req(d, "name")
    if not one("SELECT 1 FROM user WHERE id=? AND role='examiner'", (uid,)):
        raise ApiError("Examiner not found", 404)
    run("UPDATE user SET name=?,contact=?,department=? WHERE id=?",
        (s(d, "name"), s(d, "contact"), s(d, "department"), uid))
    if s(d, "password"):
        if len(s(d, "password")) < 6:
            raise ApiError("Password must be at least 6 characters")
        run("UPDATE user SET password_hash=? WHERE id=?", (generate_password_hash(s(d, "password")), uid))
    return jsonify(message="Examiner updated")


@app.get("/api/admin/students")
@auth("admin")
def students_list():
    q = "%" + request.args.get("q", "").strip() + "%"
    return jsonify(rows("""SELECT id,name,email,contact,department,status,created_at FROM user
                           WHERE role='student' AND (name LIKE ? OR email LIKE ? OR department LIKE ?)
                           ORDER BY name""", (q, q, q)))


@app.put("/api/admin/users/<int:uid>/status")
@auth("admin")
def user_status(uid):
    st = s(body(), "status")
    if st not in ("Active", "Inactive"):
        raise ApiError("Invalid status")
    if not one("SELECT 1 FROM user WHERE id=? AND role IN ('student','examiner')", (uid,)):
        raise ApiError("User not found", 404)
    run("UPDATE user SET status=? WHERE id=?", (st, uid))
    return jsonify(message="User is now " + st)


SLOT_SQL = """SELECT sl.*, e.name exam, e.status exam_status, u.name examiner
              FROM slot sl JOIN exam e ON e.id=sl.exam_id JOIN user u ON u.id=sl.examiner_id"""


@app.get("/api/admin/slots")
@auth("admin")
def admin_slots():
    q = "%" + request.args.get("q", "").strip() + "%"
    return jsonify(rows(SLOT_SQL + """ WHERE (e.name LIKE ? OR u.name LIKE ?) ORDER BY sl.date DESC, sl.start_time""",
                        (q, q)))


@app.put("/api/admin/slots/<int:sid>")
@auth("admin")
def admin_slot_update(sid):
    """Reschedule a slot (date/time/link) and/or change its examiner (exceptional situations)."""
    d = body()
    sl = one("SELECT * FROM slot WHERE id=?", (sid,))
    if not sl:
        raise ApiError("Slot not found", 404)
    if sl["status"] in ("Cancelled", "Completed"):
        raise ApiError("This slot can no longer be changed")
    dt, st, et, cap, link = slot_payload({**sl, **d, "capacity": sl["capacity"]})
    ex = int(d.get("examiner_id") or sl["examiner_id"])
    if not one("SELECT 1 FROM exam_examiner WHERE exam_id=? AND examiner_id=?", (sl["exam_id"], ex)):
        raise ApiError("Examiner is not assigned to this examination")
    if slot_conflict(ex, dt, st, et, sid):
        raise ApiError("Examiner already has an overlapping slot", 409)
    run("UPDATE slot SET date=?,start_time=?,end_time=?,meeting_link=?,examiner_id=? WHERE id=?",
        (dt, st, et, link, ex, sid))
    # keep evaluations consistent when the examiner changes
    run("UPDATE evaluation SET examiner_id=? WHERE booking_id IN (SELECT id FROM booking WHERE slot_id=?)",
        (ex, sid))
    for b in rows("SELECT student_id FROM booking WHERE slot_id=? AND status='Booked'", (sid,)):
        notify(b["student_id"], "Your examination slot was rescheduled to %s %s-%s." % (dt, st, et))
    return jsonify(message="Slot updated")


@app.get("/api/admin/bookings")
@auth("admin")
def admin_bookings():
    q = "%" + request.args.get("q", "").strip() + "%"
    return jsonify(rows("""
        SELECT b.id, b.status, b.booking_date, b.exam_id, b.slot_id, st.name student, st.email,
               e.name exam, sl.date, sl.start_time, sl.end_time, ex.name examiner, ev.total_marks
        FROM booking b JOIN user st ON st.id=b.student_id JOIN exam e ON e.id=b.exam_id
        JOIN slot sl ON sl.id=b.slot_id JOIN user ex ON ex.id=sl.examiner_id
        LEFT JOIN evaluation ev ON ev.booking_id=b.id
        WHERE (st.name LIKE ? OR st.email LIKE ? OR e.name LIKE ? OR CAST(b.id AS TEXT) LIKE ?)
        ORDER BY b.id DESC""", (q, q, q, q)))


@app.put("/api/admin/bookings/<int:bid>")
@auth("admin")
def admin_booking_move(bid):
    """Reschedule a booking to another slot (also reassigns the student to that slot's examiner)."""
    new = one("SELECT * FROM slot WHERE id=?", (body().get("slot_id"),))
    b = one("SELECT * FROM booking WHERE id=?", (bid,))
    if not b or not new:
        raise ApiError("Booking or slot not found", 404)
    if b["status"] != "Booked":
        raise ApiError("Only active bookings can be rescheduled")
    if new["exam_id"] != b["exam_id"]:
        raise ApiError("Target slot belongs to a different examination")
    if new["id"] == b["slot_id"]:
        raise ApiError("Student is already in this slot")
    if new["status"] != "Available" or new["available"] < 1:
        raise ApiError("Target slot is full or unavailable", 409)
    old = b["slot_id"]
    run("UPDATE booking SET slot_id=? WHERE id=?", (new["id"], bid))
    run("UPDATE evaluation SET examiner_id=? WHERE booking_id=?", (new["examiner_id"], bid))
    refresh_slot(old)
    refresh_slot(new["id"])
    notify(b["student_id"], "Your booking was moved to %s %s-%s." % (new["date"], new["start_time"], new["end_time"]))
    return jsonify(message="Booking rescheduled")


@app.get("/api/admin/search")
@auth("admin")
def admin_search():
    q = "%" + request.args.get("q", "").strip() + "%"
    return jsonify(
        students=rows("SELECT id,name,email,department,status FROM user WHERE role='student' "
                      "AND (name LIKE ? OR email LIKE ?) LIMIT 25", (q, q)),
        examiners=rows("SELECT id,name,email,department,status FROM user WHERE role='examiner' "
                       "AND (name LIKE ? OR email LIKE ?) LIMIT 25", (q, q)),
        exams=rows("SELECT e.id,e.name,e.type,e.status,c.code course FROM exam e JOIN course c ON c.id=e.course_id "
                   "WHERE e.name LIKE ? OR c.name LIKE ? LIMIT 25", (q, q)),
        bookings=rows("SELECT b.id,st.name student,e.name exam,b.status FROM booking b "
                      "JOIN user st ON st.id=b.student_id JOIN exam e ON e.id=b.exam_id "
                      "WHERE st.name LIKE ? OR e.name LIKE ? OR CAST(b.id AS TEXT) LIKE ? LIMIT 25", (q, q, q)))


@app.post("/api/admin/report")
@auth("admin")
def admin_report():
    d = body()
    y = int(d["year"]) if d.get("year") else None
    m = int(d["month"]) if d.get("month") else None
    if m is not None and not 1 <= m <= 12:
        raise ApiError("Invalid month")
    state = dispatch("monthly_report_task", jobs.monthly_report, y, m)
    return jsonify(message="Monthly report job %s. Check the admin mailbox (or backend/outbox)." % state)


# ================================================================ EXAMINER
def assigned(eid):
    if not one("SELECT 1 FROM exam_examiner WHERE exam_id=? AND examiner_id=?", (eid, g.user["id"])):
        raise ApiError("You are not assigned to this examination", 403)


def own_slot(sid):
    sl = one("SELECT * FROM slot WHERE id=? AND examiner_id=?", (sid, g.user["id"]))
    if not sl:
        raise ApiError("Slot not found", 404)
    return sl


@app.get("/api/examiner/dashboard")
@auth("examiner")
def ex_dashboard():
    u = g.user["id"]
    return jsonify(
        exams=rows(EXAM_SQL + " JOIN exam_examiner x ON x.exam_id=e.id WHERE x.examiner_id=? ORDER BY e.id DESC", (u,)),
        slots=one("SELECT COUNT(*) c FROM slot WHERE examiner_id=? AND status!='Cancelled'", (u,))["c"],
        booked=one("""SELECT COUNT(*) c FROM booking b JOIN slot sl ON sl.id=b.slot_id
                      WHERE sl.examiner_id=? AND b.status IN ('Booked','Completed')""", (u,))["c"],
        pending=one("""SELECT COUNT(*) c FROM booking b JOIN slot sl ON sl.id=b.slot_id
                       WHERE sl.examiner_id=? AND b.status='Booked'
                       AND NOT EXISTS(SELECT 1 FROM evaluation WHERE booking_id=b.id)""", (u,))["c"])


@app.get("/api/examiner/slots")
@auth("examiner")
def ex_slots():
    a, sql = [g.user["id"]], SLOT_SQL + " WHERE sl.examiner_id=? AND sl.status!='Cancelled'"
    if request.args.get("exam_id"):
        sql += " AND sl.exam_id=?"
        a.append(request.args["exam_id"])
    return jsonify(rows(sql + " ORDER BY sl.date, sl.start_time", a))


@app.post("/api/examiner/slots")
@auth("examiner")
def ex_slot_create():
    d = body()
    req(d, "exam_id")
    e = one("SELECT * FROM exam WHERE id=?", (d["exam_id"],))
    if not e:
        raise ApiError("Examination not found", 404)
    assigned(e["id"])
    if e["status"] != "Slot Creation" or not e["slot_create_start"] <= today() <= e["slot_create_end"]:
        raise ApiError("Slot creation is not open for this examination")
    dt, st, et, cap, link = slot_payload(d)
    if slot_conflict(g.user["id"], dt, st, et):
        raise ApiError("You already have an overlapping slot", 409)
    sid = run("""INSERT INTO slot(exam_id,examiner_id,date,start_time,end_time,capacity,available,meeting_link)
                 VALUES(?,?,?,?,?,?,?,?)""", (e["id"], g.user["id"], dt, st, et, cap, cap, link))
    return jsonify(id=sid), 201


def slot_editable(sl):
    e = one("SELECT status FROM exam WHERE id=?", (sl["exam_id"],))
    if e["status"] != "Slot Creation":
        raise ApiError("Slots can be changed only before student booking begins")
    if one("SELECT 1 FROM booking WHERE slot_id=? AND status!='Cancelled'", (sl["id"],)):
        raise ApiError("Slot already has bookings; ask the admin to reschedule it", 409)


@app.put("/api/examiner/slots/<int:sid>")
@auth("examiner")
def ex_slot_update(sid):
    sl = own_slot(sid)
    slot_editable(sl)
    dt, st, et, cap, link = slot_payload(body())
    if slot_conflict(g.user["id"], dt, st, et, sid):
        raise ApiError("You already have an overlapping slot", 409)
    run("UPDATE slot SET date=?,start_time=?,end_time=?,capacity=?,available=?,meeting_link=?,status='Available' WHERE id=?",
        (dt, st, et, cap, cap, link, sid))
    return jsonify(message="Slot updated")


@app.delete("/api/examiner/slots/<int:sid>")
@auth("examiner")
def ex_slot_delete(sid):
    sl = own_slot(sid)
    slot_editable(sl)
    if one("SELECT 1 FROM booking WHERE slot_id=?", (sid,)):
        run("UPDATE slot SET status='Cancelled' WHERE id=?", (sid,))
    else:
        run("DELETE FROM slot WHERE id=?", (sid,))
    return jsonify(message="Slot removed")


@app.get("/api/examiner/bookings")
@auth("examiner")
def ex_bookings():
    sql = """SELECT b.id, b.status, b.slot_id, st.name student, st.email, e.id exam_id, e.name exam,
                    e.results_published, sl.date, sl.start_time, sl.end_time, ev.total_marks, e.max_marks,
                    (ev.id IS NOT NULL) evaluated
             FROM booking b JOIN slot sl ON sl.id=b.slot_id JOIN exam e ON e.id=b.exam_id
             JOIN user st ON st.id=b.student_id LEFT JOIN evaluation ev ON ev.booking_id=b.id
             WHERE sl.examiner_id=? AND b.status IN ('Booked','Completed')"""
    a = [g.user["id"]]
    if request.args.get("slot_id"):
        sql += " AND b.slot_id=?"
        a.append(request.args["slot_id"])
    if request.args.get("pending") == "1":
        sql += " AND ev.id IS NULL"
    return jsonify(rows(sql + " ORDER BY sl.date, sl.start_time", a))


def own_booking(bid):
    b = one("""SELECT b.*, sl.examiner_id FROM booking b JOIN slot sl ON sl.id=b.slot_id
               WHERE b.id=? AND sl.examiner_id=?""", (bid, g.user["id"]))
    if not b:
        raise ApiError("Booking not found in your slots", 404)
    if b["status"] == "Cancelled":
        raise ApiError("Booking was cancelled")
    return b


@app.get("/api/examiner/bookings/<int:bid>/evaluation")
@auth("examiner")
def ex_eval_get(bid):
    b = own_booking(bid)
    ev = one("SELECT * FROM evaluation WHERE booking_id=?", (bid,))
    rub = rows("""SELECT r.*, (SELECT marks FROM evaluation_score s WHERE s.rubric_id=r.id AND s.evaluation_id=?) marks
                  FROM rubric r WHERE r.exam_id=? ORDER BY r.id""", (ev["id"] if ev else 0, b["exam_id"]))
    return jsonify(rubrics=rub, remarks=ev["remarks"] if ev else "", total_marks=ev["total_marks"] if ev else None)


@app.post("/api/examiner/bookings/<int:bid>/evaluate")
@auth("examiner")
def ex_evaluate(bid):
    b = own_booking(bid)
    e = one("SELECT * FROM exam WHERE id=?", (b["exam_id"],))
    if e["status"] == "Draft":
        raise ApiError("Examination is still a draft")
    if e["results_published"]:
        raise ApiError("Results are already published; evaluation is locked", 409)
    rub = rows("SELECT * FROM rubric WHERE exam_id=?", (e["id"],))
    if not rub:
        raise ApiError("No rubric defined for this examination")
    d = body()
    given = {int(x["rubric_id"]): x.get("marks") for x in d.get("scores", []) if "rubric_id" in x}
    weights = sum(r["weightage"] for r in rub)
    total, clean_scores = 0.0, []
    for r in rub:
        if r["id"] not in given:
            raise ApiError("Marks missing for '%s'" % r["criterion"])
        m = num(given[r["id"]], r["criterion"], 0)
        if m > r["max_marks"]:
            raise ApiError("Marks for '%s' cannot exceed %s" % (r["criterion"], r["max_marks"]))
        total += m / r["max_marks"] * r["weightage"]
        clean_scores.append((r["id"], m))
    total = round(total / weights * e["max_marks"], 2)
    now = today()
    ev = one("SELECT id FROM evaluation WHERE booking_id=?", (bid,))
    if ev:
        run("UPDATE evaluation SET total_marks=?,remarks=?,evaluation_date=?,examiner_id=? WHERE id=?",
            (total, s(d, "remarks"), now, g.user["id"], ev["id"]))
        run("DELETE FROM evaluation_score WHERE evaluation_id=?", (ev["id"],))
        evid = ev["id"]
    else:
        evid = run("INSERT INTO evaluation(booking_id,student_id,examiner_id,total_marks,remarks,evaluation_date) "
                   "VALUES(?,?,?,?,?,?)", (bid, b["student_id"], g.user["id"], total, s(d, "remarks"), now))
    for rid, m in clean_scores:
        run("INSERT INTO evaluation_score(evaluation_id,rubric_id,marks) VALUES(?,?,?)", (evid, rid, m))
    run("UPDATE booking SET status='Completed' WHERE id=?", (bid,))
    return jsonify(message="Evaluation saved", total_marks=total)


@app.post("/api/examiner/exams/<int:eid>/complete")
@auth("examiner")
def ex_complete(eid):
    """Mark the examiner's own slots completed; the exam becomes Completed once all slots are done."""
    assigned(eid)
    e = one("SELECT * FROM exam WHERE id=?", (eid,))
    if e["status"] not in ("Booking Open", "Closed"):
        raise ApiError("Examination must be in Booking Open or Closed status")
    pending = one("""SELECT COUNT(*) c FROM booking b JOIN slot sl ON sl.id=b.slot_id
                     WHERE sl.examiner_id=? AND b.exam_id=? AND b.status='Booked'
                     AND NOT EXISTS(SELECT 1 FROM evaluation WHERE booking_id=b.id)""", (g.user["id"], eid))["c"]
    if pending:
        raise ApiError("%d booked student(s) are still not evaluated" % pending, 409)
    run("UPDATE slot SET status='Completed' WHERE examiner_id=? AND exam_id=? AND status IN ('Available','Full')",
        (g.user["id"], eid))
    left = one("SELECT COUNT(*) c FROM slot WHERE exam_id=? AND status IN ('Available','Full')", (eid,))["c"]
    if e["status"] == "Closed" and left == 0:
        run("UPDATE exam SET status='Completed' WHERE id=?", (eid,))
        return jsonify(message="All your slots are completed; examination marked Completed")
    return jsonify(message="Your slots are completed. Examination stays open until all slots are done.")


# ================================================================ STUDENT
BOOKING_SQL = """
SELECT b.id, b.status, b.booking_date, b.exam_id, b.slot_id, e.name exam, e.type, e.max_marks,
       c.code course_code, c.name course_name, e.status exam_status, e.book_end, e.results_published,
       e.instructions, sl.date, sl.start_time, sl.end_time, sl.meeting_link, u.name examiner,
       ev.id evaluation_id, ev.total_marks, ev.remarks
FROM booking b JOIN exam e ON e.id=b.exam_id JOIN course c ON c.id=e.course_id
JOIN slot sl ON sl.id=b.slot_id JOIN user u ON u.id=sl.examiner_id
LEFT JOIN evaluation ev ON ev.booking_id=b.id
WHERE b.student_id=? ORDER BY sl.date DESC, sl.start_time"""


def my_bookings(uid):
    out = rows(BOOKING_SQL, (uid,))
    for b in out:
        b["can_cancel"] = b["status"] == "Booked" and today() <= b["book_end"]
        b["evaluated"] = b["evaluation_id"] is not None
        if not b["results_published"]:  # hide marks until the admin publishes
            b["total_marks"], b["remarks"] = None, None
    return out


@app.get("/api/student/bookings")
@auth("student")
def st_bookings():
    return jsonify(my_bookings(g.user["id"]))


@app.get("/api/student/results")
@auth("student")
def st_results():
    out = [b for b in my_bookings(g.user["id"]) if b["total_marks"] is not None]
    for b in out:
        b["scores"] = rows("""SELECT r.criterion, r.max_marks, s.marks FROM evaluation_score s
                              JOIN rubric r ON r.id=s.rubric_id WHERE s.evaluation_id=?""", (b["evaluation_id"],))
    return jsonify(out)


@app.get("/api/student/dashboard")
@auth("student")
def st_dashboard():
    bs = my_bookings(g.user["id"])
    open_exams = rows("SELECT id FROM exam WHERE status='Booking Open' AND ? BETWEEN book_start AND book_end", (today(),))
    slots = one("""SELECT COUNT(*) c FROM slot sl JOIN exam e ON e.id=sl.exam_id
                   WHERE e.status='Booking Open' AND ? BETWEEN e.book_start AND e.book_end
                   AND sl.status='Available' AND sl.date>=?""", (today(), today()))["c"]
    return jsonify(
        available_exams=len(open_exams), available_slots=slots,
        upcoming=[b for b in bs if b["status"] == "Booked" and b["date"] >= today()][::-1],
        booked=[b for b in bs if b["status"] == "Booked"],
        results=[b for b in bs if b["total_marks"] is not None])


@app.post("/api/student/bookings")
@auth("student")
def st_book():
    uid = g.user["id"]
    sl = one("SELECT * FROM slot WHERE id=?", (body().get("slot_id"),))
    if not sl:
        raise ApiError("Slot not found", 404)
    e = one("SELECT * FROM exam WHERE id=?", (sl["exam_id"],))
    if e["status"] != "Booking Open" or not e["book_start"] <= today() <= e["book_end"]:
        raise ApiError("Booking is not open for this examination")
    if sl["date"] < today():
        raise ApiError("This slot is in the past")
    if one("SELECT 1 FROM booking WHERE student_id=? AND exam_id=? AND status!='Cancelled'", (uid, e["id"])):
        raise ApiError("You already have a booking for this examination", 409)
    c = conn()
    try:
        # atomic seat grab: prevents overbooking even with concurrent requests
        cur = c.execute("""UPDATE slot SET available=available-1,
                           status=CASE WHEN available-1=0 THEN 'Full' ELSE status END
                           WHERE id=? AND status='Available' AND available>0""", (sl["id"],))
        if cur.rowcount == 0:
            c.rollback()
            raise ApiError("Slot is full or unavailable", 409)
        c.execute("INSERT INTO booking(student_id,slot_id,exam_id,booking_date) VALUES(?,?,?,?)",
                  (uid, sl["id"], e["id"], datetime.now().strftime("%Y-%m-%d %H:%M")))
        c.commit()
    except sqlite3.IntegrityError:
        c.rollback()
        raise ApiError("You already have a booking for this examination", 409)
    notify(uid, "Booked '%s' on %s %s-%s." % (e["name"], sl["date"], sl["start_time"], sl["end_time"]))
    return jsonify(message="Slot booked successfully"), 201


@app.delete("/api/student/bookings/<int:bid>")
@auth("student")
def st_cancel(bid):
    b = one("""SELECT b.*, e.book_end, e.name FROM booking b JOIN exam e ON e.id=b.exam_id
               WHERE b.id=? AND b.student_id=?""", (bid, g.user["id"]))
    if not b:
        raise ApiError("Booking not found", 404)
    if b["status"] != "Booked":
        raise ApiError("Only active bookings can be cancelled")
    if today() > b["book_end"]:
        raise ApiError("The cancellation deadline has passed")
    run("UPDATE booking SET status='Cancelled' WHERE id=?", (bid,))
    refresh_slot(b["slot_id"])
    notify(g.user["id"], "Booking for '%s' cancelled." % b["name"])
    return jsonify(message="Booking cancelled")


@app.post("/api/student/export")
@auth("student")
def st_export():
    state = dispatch("export_history_task", jobs.export_history, g.user["id"])
    return jsonify(message="Export job %s. You will be alerted when the CSV is ready." % state)


@app.get("/api/student/export/<name>")
@auth("student")
def st_export_download(name):
    if not re.fullmatch(r"history_%d_\d{14}\.csv" % g.user["id"], name):
        raise ApiError("File not found", 404)
    return send_from_directory(config.EXPORT_DIR, name, as_attachment=True)


# ================================================================ main
db.init_db()  # tables + the single admin are created programmatically at start-up

if __name__ == "__main__":
    os.makedirs(config.EXPORT_DIR, exist_ok=True)
    # reloader off: on Windows it re-scans the whole venv folder and makes everything slow
    app.run(port=5000, debug=False, use_reloader=False, threaded=True)
