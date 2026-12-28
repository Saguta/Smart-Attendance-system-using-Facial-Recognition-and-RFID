import base64
import re

import cv2
import numpy as np
import pytest

from app import config, db, face
from app.web import create_app
from bridge.serial_bridge import parse_line

BLANK = "data:image/png;base64," + base64.b64encode(cv2.imencode(".png", np.zeros((200, 200, 3), np.uint8))[1]).decode()


@pytest.fixture
def app(data_dir, monkeypatch):
    monkeypatch.setattr(config, "DEMO_MODE", False)
    return create_app()


def csrf(client):
    page = client.get("/login").get_data(as_text=True)
    found = re.search(r'name="csrf" value="(\w+)"', page)
    if not found:  # signed in: the sign-out form carries it
        found = re.search(r'name="csrf" value="(\w+)"', client.get("/dashboard").get_data(as_text=True))
    return found.group(1)


def post(client, url, **data):
    return client.post(url, data={"csrf": csrf(client), **data}, follow_redirects=True)


def teacher(app):
    c = app.test_client()
    post(c, "/signup/teacher", full_name="T One", email="t@example.com", password="password1",
         teacher_code=config.TEACHER_CODE)
    return c


def student(app, monkeypatch, uid="AABBCCDD"):
    monkeypatch.setattr(face, "decode", lambda url: url)
    monkeypatch.setattr(face, "embed", lambda img: np.array([1.0, 0.0] if img == "me" else [0.0, 1.0], np.float32))
    c = app.test_client()
    post(c, "/signup/student", full_name="S One", email="s@example.com", password="password1",
         student_number="s1", card_uid=uid, consent="on", photo="me")
    return c


def test_every_page_loads(app):
    c = app.test_client()
    for url in ("/", "/login", "/signup/teacher", "/signup/student", "/static/camera.js"):
        assert c.get(url).status_code == 200, url


def test_wrong_teacher_code_creates_nothing(app):
    r = post(app.test_client(), "/signup/teacher", full_name="X", email="x@example.com",
             password="password1", teacher_code="guess")
    assert "not correct" in r.get_data(as_text=True)
    assert db.connect().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_post_without_csrf_is_rejected(app):
    assert app.test_client().post("/login", data={"email": "a", "password": "b"}).status_code == 400


def test_student_cannot_open_teacher_pages(app, monkeypatch):
    s = student(app, monkeypatch)
    assert s.get("/reports").status_code == 403


def test_full_check_in_flow(app, monkeypatch):
    t, s = teacher(app), student(app, monkeypatch)
    post(t, "/classes", code="CS1", name="Class", late_after_min="10")
    post(s, "/classes/1/join")
    post(t, "/classes/1/start")
    token = csrf(t)

    def check(**body):
        return t.post("/kiosk/1/check", json=body, headers={"X-CSRF": token}).get_json()

    assert check(card_uid="aa:bb:cc:dd", photo="me")["ok"]
    assert check(card_uid="AABBCCDD", photo="friend")["why"] == "Face doesn't match card."
    assert check(card_uid="11223344", photo="me")["why"] == "Card isn't registered."
    # the demo shortcut must do nothing outside demo mode
    assert not check(card_uid="AABBCCDD", photo="friend", simulate="match")["ok"]
    post(t, "/kiosk/1/end")
    assert "up to date" in post(t, "/reports/refresh").get_data(as_text=True)
    page = t.get("/reports").get_data(as_text=True)
    assert "S One" in page and "100.0%" in page


def test_reader_bridge(app):
    t = teacher(app)
    c = app.test_client()
    assert c.post("/api/tap", json={"card_uid": "A1B2C3D4"}).status_code == 403
    assert c.post("/api/tap", json={"card_uid": "A1B2C3D4"},
                  headers={"X-Device-Token": config.DEVICE_TOKEN}).status_code == 200
    assert t.get("/kiosk/pending").get_json() == {"card_uid": "A1B2C3D4"}
    assert parse_line("UID:0A1B2C3D\r\n") == "0A1B2C3D" and parse_line("READY") is None


def test_real_face_models_load_and_reject_empty_picture():
    with pytest.raises(face.FaceError, match="No face"):
        face.embed(face.decode(BLANK))


def test_session_modes_departure_and_admin(app, monkeypatch):
    t, s = teacher(app), student(app, monkeypatch)
    post(t, "/classes", code="CS1", name="Class", late_after_min="10")
    post(s, "/classes/1/join")
    post(t, "/classes/1/start", mode="rfid")
    token = csrf(t)

    def check(n, **body):
        return t.post(f"/kiosk/{n}/check", json=body, headers={"X-CSRF": token}).get_json()

    assert check(1, card_uid="AABBCCDD")["title"] == "Checked in"
    assert check(1, card_uid="AABBCCDD")["title"] == "Already checked in"
    with db.connect() as con:
        con.execute("UPDATE marks SET arrived_at='2020-01-01T08:00:00'")
    assert check(1, card_uid="AABBCCDD")["title"] == "Departure recorded"
    post(t, "/kiosk/1/end")
    post(t, "/classes/1/start", mode="face")
    assert check(2, photo="me")["name"] == "S One"
    assert check(2, photo="friend")["why"] == "Face not recognised in this class."

    admin = app.test_client()
    post(admin, "/signup/admin", full_name="A", email="a@example.com", password="password1")
    assert app.test_client().get("/signup/admin").status_code == 403
    assert t.post("/admin/users/2/remove", data={"csrf": token}).status_code == 403
    post(admin, "/admin/users/2/remove")
    assert db.connect().execute("SELECT COUNT(*) FROM faces").fetchone()[0] == 0
    assert s.get("/dashboard").status_code == 302  # signed out
