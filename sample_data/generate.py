"""Creates the sample data set:  python sample_data/generate.py

Everything is invented. The files are committed, so you only need this to change them.
Dirty records are added on purpose so you can see what silver cleans and quarantines.
"""
import json
import random
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent
rng = random.Random(42)

NAMES = ["Tariro Moyo", "Daniel Khumalo", "Amina Said", "Joel Phiri", "Lindiwe Ncube", "Farai Dube",
         "Grace Banda", "Samuel Okoro", "Priya Naidoo", "Chipo Mlambo", "Kwame Mensah", "Sara Haddad"]
students = [{"student_id": 100 + i, "full_name": n, "student_number": f"S{2026000 + i}",
             "card_uid": f"{0xA1B2C300 + i:08X}"} for i, n in enumerate(NAMES, 1)]
teachers = [{"teacher_id": 1, "full_name": "Rudo Chikafu", "email": "rudo@example.com"},
            {"teacher_id": 2, "full_name": "Peter Mokoena", "email": "peter@example.com"}]
classes = [{"class_id": 1, "code": "CS101", "name": "Programming basics", "late_after_min": 10, "teacher_id": 1},
           {"class_id": 2, "code": "EE201", "name": "Embedded systems", "late_after_min": 10, "teacher_id": 2}]
enrollments = ([{"class_id": 1, "student_id": s["student_id"]} for s in students[:8]]
               + [{"class_id": 2, "student_id": s["student_id"]} for s in students[4:]])

sessions, scans, expected = [], [], Counter()


def scan(session, at, uid, score):
    event = {"event_id": f"E{len(scans) + 1:05d}", "scanned_at": at.isoformat(), "card_uid": uid,
             "session_id": session, "device_id": "sim-door-1", "face_score": score}
    scans.append(event)
    return event


good = lambda: round(rng.uniform(0.55, 0.92), 3)
bad = lambda: round(rng.uniform(0.02, 0.28), 3)

sid = 0
for day in range(14, 19):  # Monday 14 to Friday 18 December 2026
    for cls, hour in ((classes[0], 9), (classes[1], 11)):
        sid += 1
        start = datetime(2026, 12, day, hour)
        sessions.append({"session_id": sid, "class_id": cls["class_id"], "started_at": start.isoformat()})
        roster = [s for s in students if {"class_id": cls["class_id"], "student_id": s["student_id"]} in enrollments]
        for s in roster:
            plan = rng.choices(["present", "late", "absent", "retry", "borrowed", "double"],
                               [62, 12, 10, 6, 5, 5])[0]
            leaves = plan == "present" and rng.random() < 0.5
            early = start + timedelta(minutes=rng.randint(0, 9), seconds=rng.randint(0, 59))
            uid = s["card_uid"]
            if plan == "present":
                scan(sid, early, uid, good()); expected["present"] += 1
                if leaves:
                    scan(sid, start + timedelta(minutes=55), uid, good()); expected["departure"] += 1
            elif plan == "late":
                scan(sid, start + timedelta(minutes=rng.randint(12, 35)), uid, good()); expected["late"] += 1
            elif plan == "absent":
                expected["absent"] += 1
            elif plan == "retry":  # first face capture fails, second works
                scan(sid, early, uid, bad()); scan(sid, early + timedelta(seconds=20), uid, good())
                expected["refused"] += 1; expected["present"] += 1
            elif plan == "borrowed":  # a friend uses the card
                scan(sid, early, uid, bad()); expected["refused"] += 1; expected["absent"] += 1
            else:  # tapped twice
                scan(sid, early, uid, good()); scan(sid, early + timedelta(seconds=30), uid, good())
                expected["present"] += 1; expected["duplicate"] += 1

# Deliberate problems
first = datetime(2026, 12, 14, 9, 5)
scan(1, first, "DEADBEEF", good()); expected["refused"] += 1                  # card nobody owns
scan(1, first, students[11]["card_uid"], good()); expected["refused"] += 1    # not in that class
messy = next(e for e in scans if e["face_score"] > 0.5)
messy["card_uid"] = ":".join(messy["card_uid"][i:i + 2] for i in (0, 2, 4, 6)).lower()  # silver normalises
resent = [dict(scans[3]), dict(scans[10])]                                    # reader re-sent two events
broken = [{"event_id": "X1", "scanned_at": "yesterday", "card_uid": "A1B2C301", "session_id": 1},
          {"event_id": "X2", "scanned_at": first.isoformat(), "card_uid": "", "session_id": 1},
          {"event_id": "X3", "scanned_at": first.isoformat(), "card_uid": "A1B2C301", "session_id": 999}]
expected["quarantine"] = len(broken) + 1
lines = [json.dumps(r) for r in scans + resent + broken] + ['{"event_id": "X4", "scanned_at": ']


def write(name, rows):
    (OUT / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="\n")


for name, rows in (("students", students), ("teachers", teachers), ("classes", classes),
                   ("enrollments", enrollments), ("sessions", sessions)):
    write(name, rows)
(OUT / "scans.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
(OUT / "expected.json").write_text(json.dumps(dict(sorted(expected.items())), indent=2) + "\n",
                                   encoding="utf-8", newline="\n")
print(len(lines), "scan lines;", dict(expected))
