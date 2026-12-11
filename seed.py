"""Optional demo data:  python seed.py
Creates 2 examiners, 2 students, 1 course and 2 examinations (one with slots, booking open)."""
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

import db

db.init_db()
c = db.connect()
d = lambda n: (date.today() + timedelta(days=n)).isoformat()


def user(name, email, pw, role, dept):
    c.execute("INSERT OR IGNORE INTO user(name,email,password_hash,role,department,contact) VALUES(?,?,?,?,?,?)",
              (name, email, generate_password_hash(pw), role, dept, "9999999999"))


user("Dr. Rao", "examiner1@emp.com", "examiner123", "examiner", "Computer Science")
user("Dr. Mehta", "examiner2@emp.com", "examiner123", "examiner", "Data Science")
user("Asha Student", "student1@emp.com", "student123", "student", "BS Data Science")
user("Ravi Student", "student2@emp.com", "student123", "student", "BS Data Science")
c.execute("INSERT OR IGNORE INTO course(code,name,description) VALUES('MAD2','Modern Application Development II','Flask, Vue, Redis, Celery')")
cid = c.execute("SELECT id FROM course WHERE code='MAD2'").fetchone()[0]
ex = [r[0] for r in c.execute("SELECT id FROM user WHERE role='examiner'")]

if not c.execute("SELECT 1 FROM exam").fetchone():
    for name, status in (("MAD2 Project Viva", "Booking Open"), ("MAD2 Practical Test", "Draft")):
        eid = c.execute("""INSERT INTO exam(course_id,name,type,duration,max_marks,slot_create_start,slot_create_end,
                           book_start,book_end,status,instructions) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (cid, name, "Viva" if "Viva" in name else "Practical", 20, 100,
                         d(-5), d(10), d(-1), d(20), status, "Carry your ID card and join 5 minutes early.")).lastrowid
        for e_id in ex:
            c.execute("INSERT INTO exam_examiner VALUES(?,?)", (eid, e_id))
        for crit, mx, w in (("Understanding of code", 10, 40), ("Demo & features", 10, 40), ("Communication", 10, 20)):
            c.execute("INSERT INTO rubric(exam_id,criterion,max_marks,weightage,description) VALUES(?,?,?,?,?)",
                      (eid, crit, mx, w, crit))
        if status == "Booking Open":
            for i, e_id in enumerate(ex):
                c.execute("INSERT INTO slot(exam_id,examiner_id,date,start_time,end_time,capacity,available) "
                          "VALUES(?,?,?,?,?,?,?)", (eid, e_id, d(3 + i), "10:00", "12:00", 3, 3))
c.commit()
print("Seeded. Logins: admin@emp.com/admin123, examiner1@emp.com/examiner123, student1@emp.com/student123")
