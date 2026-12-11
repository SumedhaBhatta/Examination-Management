"""Database layer: schema is created programmatically; the single admin is seeded here."""
import sqlite3
from werkzeug.security import generate_password_hash
import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS user(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','examiner','student')),
    contact TEXT,
    department TEXT,
    status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Inactive')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
-- guarantees that only ONE admin can ever exist
CREATE UNIQUE INDEX IF NOT EXISTS one_admin ON user(role) WHERE role='admin';

CREATE TABLE IF NOT EXISTS course(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Inactive'))
);

CREATE TABLE IF NOT EXISTS exam(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL REFERENCES course(id),
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('Viva','Practical','Project Demo','Assessment')),
    duration INTEGER NOT NULL,
    max_marks REAL NOT NULL,
    slot_create_start TEXT NOT NULL,
    slot_create_end TEXT NOT NULL,
    book_start TEXT NOT NULL,
    book_end TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Draft'
        CHECK(status IN ('Draft','Slot Creation','Booking Open','Closed','Completed')),
    instructions TEXT,
    results_published INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS exam_examiner(
    exam_id INTEGER NOT NULL REFERENCES exam(id),
    examiner_id INTEGER NOT NULL REFERENCES user(id),
    PRIMARY KEY(exam_id, examiner_id)
);

CREATE TABLE IF NOT EXISTS rubric(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER NOT NULL REFERENCES exam(id),
    criterion TEXT NOT NULL,
    max_marks REAL NOT NULL,
    weightage REAL NOT NULL,
    description TEXT
);

CREATE TABLE IF NOT EXISTS slot(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER NOT NULL REFERENCES exam(id),
    examiner_id INTEGER NOT NULL REFERENCES user(id),
    date TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK(capacity >= 1),
    available INTEGER NOT NULL CHECK(available >= 0),
    status TEXT NOT NULL DEFAULT 'Available'
        CHECK(status IN ('Available','Full','Cancelled','Completed')),
    meeting_link TEXT
);

CREATE TABLE IF NOT EXISTS booking(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES user(id),
    slot_id INTEGER NOT NULL REFERENCES slot(id),
    exam_id INTEGER NOT NULL REFERENCES exam(id),
    booking_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Booked' CHECK(status IN ('Booked','Cancelled','Completed'))
);
-- a student can hold only one non-cancelled booking per examination (blocks duplicates)
CREATE UNIQUE INDEX IF NOT EXISTS one_active_booking
    ON booking(student_id, exam_id) WHERE status != 'Cancelled';

CREATE TABLE IF NOT EXISTS evaluation(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL UNIQUE REFERENCES booking(id),
    student_id INTEGER NOT NULL REFERENCES user(id),
    examiner_id INTEGER NOT NULL REFERENCES user(id),
    total_marks REAL NOT NULL,
    remarks TEXT,
    evaluation_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Submitted'
);

CREATE TABLE IF NOT EXISTS evaluation_score(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    evaluation_id INTEGER NOT NULL REFERENCES evaluation(id),
    rubric_id INTEGER NOT NULL REFERENCES rubric(id),
    marks REAL NOT NULL,
    UNIQUE(evaluation_id, rubric_id)
);

CREATE INDEX IF NOT EXISTS ix_slot_exam ON slot(exam_id, status);
CREATE INDEX IF NOT EXISTS ix_slot_examiner ON slot(examiner_id, date);
CREATE INDEX IF NOT EXISTS ix_booking_slot ON booking(slot_id, status);
CREATE INDEX IF NOT EXISTS ix_booking_exam ON booking(exam_id);
CREATE INDEX IF NOT EXISTS ix_eval_student ON evaluation(student_id);

CREATE TABLE IF NOT EXISTS notification(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES user(id),
    message TEXT NOT NULL,
    link TEXT,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_note_user ON notification(user_id, id);
"""


def connect():
    conn = sqlite3.connect(config.DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db():
    """Create all tables and the single admin account (idempotent)."""
    conn = connect()
    conn.execute("PRAGMA journal_mode=WAL")  # lets Celery workers and Flask share the file
    conn.executescript(SCHEMA)
    if not conn.execute("SELECT 1 FROM user WHERE role='admin'").fetchone():
        conn.execute(
            "INSERT INTO user(name,email,password_hash,role) VALUES(?,?,?,'admin')",
            ("Administrator", config.ADMIN_EMAIL, generate_password_hash(config.ADMIN_PASSWORD)),
        )
    conn.commit()
    conn.close()
