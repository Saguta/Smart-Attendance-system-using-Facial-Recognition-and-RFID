"""Load the sample data into a demo database:  .\run.bat demo"""
import json
import shutil

from werkzeug.security import generate_password_hash

from app import config, db

PASSWORD = "demo1234"
SAMPLE = config.ROOT / "sample_data"


def rows(name):
    return [json.loads(x) for x in (SAMPLE / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]


def seed() -> bool:
    con = db.connect()
    if con.execute("SELECT 1 FROM users").fetchone():
        con.close()
        return False
    pw = generate_password_hash(PASSWORD)
    with con:
        for t in rows("teachers"):
            con.execute("INSERT INTO users(id,role,full_name,email,password_hash) VALUES(?,'teacher',?,?,?)",
                        (t["teacher_id"], t["full_name"], t["email"], pw))
        for s in rows("students"):
            email = s["full_name"].split()[0].lower() + "@example.com"
            con.execute("INSERT INTO users(id,role,full_name,email,password_hash,student_number,card_uid) VALUES(?,'student',?,?,?,?,?)",
                        (s["student_id"], s["full_name"], email, pw, s["student_number"], s["card_uid"]))
        con.execute("INSERT INTO users(role,full_name,email,password_hash) VALUES('admin','Demo Admin','admin@example.com',?)", (pw,))
        for c in rows("classes"):
            con.execute("INSERT INTO classes VALUES(?,?,?,?,?)",
                        (c["class_id"], c["code"], c["name"], c["teacher_id"], c["late_after_min"]))
        con.executemany("INSERT INTO enrollments VALUES(:class_id,:student_id)", rows("enrollments"))
        con.executemany("INSERT INTO sessions(id,class_id,started_at,ended_at) VALUES(:session_id,:class_id,:started_at,:started_at)", rows("sessions"))
    con.close()
    shutil.copy(SAMPLE / "scans.jsonl", db.landing("scans") / "sample.jsonl")
    db.export_reference()
    return True


if __name__ == "__main__":
    if not config.DEMO_MODE:
        raise SystemExit("Refusing to load sample accounts outside demo mode. Use: .\\run.bat demo")
    print("Sample data loaded." if seed() else "Demo database already has data.")
