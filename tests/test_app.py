import base64
import re

import cv2
import numpy as np
import pytest

from app import config, db, face, web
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


def fake_face(img):
    """"me", "me-left" and "me-right" are one person facing, turned left and turned right."""
    turn = {"me-left": 0.3, "me-right": -0.3}.get(img, 0.0)
    return np.array([1.0, 0.0] if img.startswith("me") else [0.0, 1.0], np.float32), turn


def checker(client, session_id, token, turns=True):
    """Check in like the kiosk does, answering the head-turn request."""
    def post_json(body):
        return client.post(f"/kiosk/{session_id}/check", json=body, headers={"X-CSRF": token}).get_json()

    def check(**body):
        r = post_json(body)
        if r.get("challenge") and turns:
            r = post_json({"challenge": r["challenge"], "photo": "me-" + r["direction"]})
        return r
    return check


def student(app, monkeypatch, uid="AABBCCDD"):
    monkeypatch.setattr(face, "decode", lambda url: url)
    monkeypatch.setattr(face, "embed", lambda img: fake_face(img)[0])
    monkeypatch.setattr(face, "analyse", fake_face)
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

    check = checker(t, 1, token)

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
    assert checker(t, 2, token)(photo="me")["name"] == "S One"
    assert check(2, photo="friend")["why"] == "Face not recognised in this class."

    admin = app.test_client()
    post(admin, "/signup/admin", full_name="A", email="a@example.com", password="password1")
    assert app.test_client().get("/signup/admin").status_code == 403
    assert t.post("/admin/users/2/remove", data={"csrf": token}).status_code == 403
    post(admin, "/admin/users/2/remove")
    assert db.connect().execute("SELECT COUNT(*) FROM faces").fetchone()[0] == 0
    assert s.get("/dashboard").status_code == 302  # signed out


def test_edit_own_profile(app):
    t = teacher(app)
    base = {"full_name": "New Name", "email": "t@example.com", "department": "CE"}
    assert "Profile saved" in post(t, "/profile", **base).get_data(as_text=True)
    changed = {**base, "email": "new@example.com"}
    assert "current password" in post(t, "/profile", **changed).get_data(as_text=True)
    assert "Profile saved" in post(t, "/profile", password="password1", **changed).get_data(as_text=True)


def test_large_uploaded_photo_is_accepted(app, monkeypatch):
    monkeypatch.setattr(face, "decode", lambda url: url)
    monkeypatch.setattr(face, "embed", lambda img: np.array([1.0, 0.0], np.float32))
    c = app.test_client()
    r = post(c, "/signup/student", full_name="S", email="big@example.com", password="password1",
             student_number="s9", consent="on", photo="x" * 2_000_000)
    assert r.status_code == 200 and "My attendance" in r.get_data(as_text=True)


def test_signed_in_navigation(app, monkeypatch):
    s = student(app, monkeypatch)
    for url in ("/login", "/signup/student", "/signup/teacher"):
        assert s.get(url).headers["Location"] == "/dashboard", url
    for url in ("/dashboard", "/dashboard/classes", "/dashboard/face", "/profile"):
        assert s.get(url).status_code == 200, url
    assert "My dashboard" in s.get("/").get_data(as_text=True)
    assert "Sign in</a>" not in s.get("/").get_data(as_text=True)


def test_automatic_camera_and_demo_pretence(app, monkeypatch):
    monkeypatch.setattr(config, "DEMO_MODE", True)
    t, s = teacher(app), student(app, monkeypatch)
    post(t, "/classes", code="CS1", name="Class", late_after_min="10")
    post(s, "/classes/1/join")
    post(t, "/classes/1/start", mode="face")
    token = csrf(t)

    check = checker(t, 1, token)

    first = check(auto=True, photo="me")
    again = check(auto=True, photo="me")
    assert first["title"] == "Checked in" and again["quiet"]
    assert len(list((config.DATA_DIR / "landing" / "scans").glob("*.jsonl"))[0].read_text().splitlines()) == 1
    # a student with face photos cannot be waved through by the demo pretence
    assert not check(card_uid="AABBCCDD", photo="friend", simulate="match")["ok"]


def test_face_scan_tolerates_a_missed_angle(app, monkeypatch):
    def embed(img):
        if img == "hidden":
            raise face.FaceError("No face found.")
        return np.array([1.0, 0.0], np.float32)

    monkeypatch.setattr(face, "decode", lambda url: url)
    monkeypatch.setattr(face, "embed", embed)
    details = dict(full_name="S", password="password1", consent="on")
    bad = post(app.test_client(), "/signup/student", email="a@example.com", student_number="a1",
               photo=["me", "hidden", "hidden"], **details)
    assert "No face found" in bad.get_data(as_text=True)
    post(app.test_client(), "/signup/student", email="b@example.com", student_number="b1",
         photo=["me", "me", "me", "hidden", "hidden"], **details)
    assert db.connect().execute("SELECT COUNT(*) FROM faces").fetchone()[0] == 3


def test_a_still_photo_fails_the_head_turn(app, monkeypatch):
    t, s = teacher(app), student(app, monkeypatch)
    post(t, "/classes", code="CS1", name="Class", late_after_min="10")
    post(s, "/classes/1/join")
    post(t, "/classes/1/start")
    token = csrf(t)
    check = checker(t, 1, token, turns=False)
    asked = check(card_uid="AABBCCDD", photo="me")
    assert asked["direction"] in ("left", "right") and not asked["ok"]
    wrong = "me-right" if asked["direction"] == "left" else "me-left"
    for photo in ("me", wrong, "friend"):  # not turned, wrong way, someone else
        assert check(challenge=asked["challenge"], photo=photo) == {"pending": True}, photo
    web.challenges[asked["challenge"]]["until"] = 0  # time is up
    assert check(challenge=asked["challenge"], photo="me")["why"] == "Head turn not seen."
    post(t, "/kiosk/1/end")
    post(t, "/reports/refresh")
    assert "liveness failed" in t.get("/reports").get_data(as_text=True)


def test_head_turn_direction():
    eyes = [100, 100, 200, 100]  # right eye, left eye (as they appear in the picture)
    assert face.head_turn([0, 0, 0, 0, *eyes, 150, 150]) == 0
    assert face.head_turn([0, 0, 0, 0, *eyes, 180, 150]) > 0.18  # nose towards their left
    assert face.head_turn([0, 0, 0, 0, *eyes, 120, 150]) < -0.18
