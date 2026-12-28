"""The app's operational database (SQLite), and the hand-off to the lakehouse landing folder."""
import json
import sqlite3
from pathlib import Path

from app import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('admin','teacher','student')),
  full_name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
  student_number TEXT UNIQUE, card_uid TEXT UNIQUE,
  department TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS faces(
  id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  embedding BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS classes(
  id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  teacher_id INTEGER NOT NULL REFERENCES users(id), late_after_min INTEGER NOT NULL DEFAULT 10);
CREATE TABLE IF NOT EXISTS enrollments(
  class_id INTEGER NOT NULL REFERENCES classes(id), student_id INTEGER NOT NULL REFERENCES users(id),
  PRIMARY KEY(class_id, student_id));
CREATE TABLE IF NOT EXISTS sessions(
  id INTEGER PRIMARY KEY, class_id INTEGER NOT NULL REFERENCES classes(id),
  started_at TEXT NOT NULL, ended_at TEXT,
  mode TEXT NOT NULL DEFAULT 'both' CHECK(mode IN ('both','rfid','face')));
CREATE TABLE IF NOT EXISTS marks(
  session_id INTEGER NOT NULL, student_id INTEGER NOT NULL, arrived_at TEXT NOT NULL,
  PRIMARY KEY(session_id, student_id));
"""


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DATA_DIR / "app.db", timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return con


def landing(name: str) -> Path:
    folder = config.DATA_DIR / "landing" / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def record_scan(event: dict) -> None:
    """Landing files are append-only: this is the raw history the pipeline is built from."""
    day = event["scanned_at"][:10]
    with open(landing("scans") / f"{day}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


def export_reference() -> None:
    """Snapshot the reference tables for bronze. Passwords and face data are never exported."""
    queries = {
        "students": "SELECT id AS student_id, full_name, student_number, card_uid FROM users WHERE role='student'",
        "classes": "SELECT id AS class_id, code, name, late_after_min FROM classes",
        "enrollments": "SELECT class_id, student_id FROM enrollments",
        "sessions": "SELECT id AS session_id, class_id, started_at, mode FROM sessions",
    }
    con = connect()
    for name, sql in queries.items():
        rows = "".join(json.dumps(dict(r)) + "\n" for r in con.execute(sql))
        (landing(name) / "snapshot.jsonl").write_text(rows, encoding="utf-8")
    con.close()
