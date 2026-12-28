"""Web app: sign-up, sign-in, classes, sessions, check-in kiosk and reports."""
import functools
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime

from deltalake import DeltaTable
from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from app import config, db, face
from pipeline.threshold import MATCH_THRESHOLD

UID = re.compile(r"(?:[0-9A-F]{8}|[0-9A-F]{14}|[0-9A-F]{20})")
pipeline_lock = threading.Lock()
pending_tap = {}  # last card sent by the reader bridge, waiting for the kiosk
in_view = {}  # (session, student) -> when the automatic camera last saw them
AWAY_SECONDS = 60  # out of view this long before the camera records them again
challenges = {}  # head-turn checks waiting for an answer, by id
TURN_SECONDS = 8
FACING = 0.15  # head_turn below this counts as looking at the camera
TURNED = 0.18  # how much it must change in the requested direction


def clean_uid(value: str) -> str:
    return re.sub(r"[\s:\-]", "", value or "").upper()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def con() -> sqlite3.Connection:
    if "con" not in g:
        g.con = db.connect()
    return g.con


def one(sql, *args):
    return con().execute(sql, args).fetchone()


def many(sql, *args):
    return con().execute(sql, args).fetchall()


def secret_key() -> str:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = config.DATA_DIR / "secret.key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text()


def need(role):
    def wrap(view):
        @functools.wraps(view)
        def inner(*a, **kw):
            if not g.user:
                return redirect(url_for("login"))
            if g.user["role"] != role:
                abort(403)
            return view(*a, **kw)
        return inner
    return wrap


def gold(name):
    path = config.DATA_DIR / "lakehouse" / "gold" / name
    if not path.exists():
        return []
    return DeltaTable(str(path)).to_pyarrow_table().to_pylist()


def refresh_lakehouse() -> str:
    """Spark runs in its own process so its memory is released when it finishes."""
    with pipeline_lock:
        db.export_reference()
        # The pipeline must read the same data folder as the app.
        done = subprocess.run([sys.executable, "-m", "pipeline.run"], cwd=config.ROOT,
                              env={**os.environ, "SA_DATA": str(config.DATA_DIR)}, capture_output=True, text=True, timeout=600)
    return "" if done.returncode == 0 else (done.stderr.strip().splitlines() or ["unknown error"])[-1]


def face_templates(photos):
    """One template per usable photo. A turned head can hide the face, so a scan may lose one or two."""
    good, problem = [], None
    for p in photos:
        try:
            good.append(face.embed(face.decode(p)))
        except face.FaceError as e:
            problem = e
    if problem and len(good) < 3:
        raise problem
    return good


def create_app() -> Flask:
    app = Flask(__name__)
    app.config.update(SECRET_KEY=secret_key(), MAX_CONTENT_LENGTH=8 * 1024 * 1024,
                      SESSION_COOKIE_SAMESITE="Lax")

    @app.before_request
    def load_user():
        g.user = one("SELECT * FROM users WHERE id=? AND active=1", session.get("uid"))
        if request.method == "POST" and request.endpoint != "api_tap":
            token = request.form.get("csrf") or request.headers.get("X-CSRF", "")
            if not secrets.compare_digest(token, session.get("csrf", "-")):
                abort(400, "The form expired. Reload the page and try again.")

    @app.teardown_request
    def close(_):
        if "con" in g:
            g.pop("con").close()

    @app.context_processor
    def common():
        session.setdefault("csrf", secrets.token_hex(16))
        return {"csrf": session["csrf"], "demo": config.DEMO_MODE}

    def sign_in(user_id):
        session.clear()
        session["uid"] = user_id

    @app.get("/")
    def home():
        page = (config.ROOT / "index.html").read_text(encoding="utf-8")
        if g.user:  # swap the sign-in links for a way back to your own pages
            page = page.replace('<a href="/login">Sign in</a>', '<a href="/dashboard">My dashboard</a>')
            page = page.replace('<a href="/signup/student">Sign up</a>', "")
        return page

    # ---------- accounts ----------
    @app.route("/signup/<role>", methods=["GET", "POST"])
    def signup(role):
        if role not in ("admin", "teacher", "student"):
            abort(404)
        if g.user:
            flash("You are already signed in. Sign out first to create another account.")
            return redirect(url_for("dashboard"))
        # Only the first administrator can sign up; this is the one-time setup of a new install.
        if role == "admin" and one("SELECT 1 FROM users WHERE role='admin'"):
            abort(403)
        if request.method == "POST":
            try:
                sign_in(create_account(role, request.form))
                return redirect(url_for("dashboard"))
            except ValueError as e:  # includes FaceError
                flash(str(e))
        return render_template("signup.html", role=role, form=request.form)

    def create_account(role, form):
        name = form.get("full_name", "").strip()
        email = form.get("email", "").strip().lower()
        password = form.get("password", "")
        if not name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("Enter your name and a valid email address.")
        if len(password) < 8:
            raise ValueError("Use a password of at least 8 characters.")
        number = uid = None
        embeddings = []
        if role == "admin":
            pass
        elif role == "teacher":
            if not secrets.compare_digest(form.get("teacher_code", "").encode(), config.TEACHER_CODE.encode()):
                raise ValueError("That teacher code is not correct.")
        else:
            number = form.get("student_number", "").strip().upper()
            if not number:
                raise ValueError("Enter your student number.")
            uid = clean_uid(form.get("card_uid")) or secrets.token_hex(4).upper()  # virtual card
            if not UID.fullmatch(uid):
                raise ValueError("A card number is 8, 14 or 20 characters using 0-9 and A-F.")
            if not form.get("consent"):
                raise ValueError("Tick the consent box to store your face data.")
            photos = [p for p in form.getlist("photo") if p]
            if not 1 <= len(photos) <= 5:
                raise ValueError("Take between 1 and 5 face photos.")
            embeddings = face_templates(photos)
        try:
            with con():
                user_id = con().execute(
                    "INSERT INTO users(role,full_name,email,password_hash,student_number,card_uid,department) VALUES(?,?,?,?,?,?,?)",
                    (role, name, email, generate_password_hash(password), number, uid,
                     form.get("department", "").strip())).lastrowid
                con().executemany("INSERT INTO faces(student_id,embedding) VALUES(?,?)",
                                  [(user_id, e.tobytes()) for e in embeddings])
        except sqlite3.IntegrityError:
            raise ValueError("That email, student number or card is already registered.")
        return user_id

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.user:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            user = one("SELECT * FROM users WHERE active=1 AND email=?", request.form.get("email", "").strip().lower())
            if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
                sign_in(user["id"])
                return redirect(url_for("dashboard"))
            time.sleep(1)  # slows password guessing
            flash("Email or password is wrong.")
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/profile", methods=["GET", "POST"])
    def profile():
        if not g.user:
            return redirect(url_for("login"))
        if request.method == "POST":
            form = request.form
            name = form.get("full_name", "").strip()
            email = form.get("email", "").strip().lower()
            new = form.get("new_password", "")
            # Changing how you sign in needs your current password.
            sensitive = new or email != g.user["email"]
            if not name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                flash("Enter your name and a valid email address.")
            elif new and len(new) < 8:
                flash("Use a password of at least 8 characters.")
            elif sensitive and not check_password_hash(g.user["password_hash"], form.get("password", "")):
                flash("Enter your current password to change your email or password.")
            else:
                try:
                    with con():
                        con().execute("UPDATE users SET full_name=?, email=?, department=?, password_hash=? WHERE id=?",
                                      (name, email, form.get("department", "").strip(),
                                       generate_password_hash(new) if new else g.user["password_hash"], g.user["id"]))
                    db.export_reference()
                    flash("Profile saved.")
                    return redirect(url_for("profile"))
                except sqlite3.IntegrityError:
                    flash("That email is already used by another account.")
        return render_template("profile.html")

    @app.post("/delete-face")
    @need("student")
    def delete_face():
        with con():
            con().execute("DELETE FROM faces WHERE student_id=?", (g.user["id"],))
        flash("Your face data was deleted. You can't check in by face until it is added again.")
        return redirect(url_for("dashboard", view="face"))

    @app.post("/add-face")
    @need("student")
    def add_face():
        try:
            embeddings = face_templates([p for p in request.form.getlist("photo")[:5] if p])
            if not embeddings or not request.form.get("consent"):
                raise ValueError("Take a photo and tick the consent box.")
            with con():
                con().execute("DELETE FROM faces WHERE student_id=?", (g.user["id"],))
                con().executemany("INSERT INTO faces(student_id,embedding) VALUES(?,?)",
                                  [(g.user["id"], e.tobytes()) for e in embeddings])
            flash("Face photos saved.")
        except ValueError as e:
            flash(str(e))
        return redirect(url_for("dashboard", view="face"))

    # ---------- dashboards ----------
    @app.get("/dashboard")
    @app.get("/dashboard/<any(classes, face):view>")
    def dashboard(view="attendance"):
        if not g.user:
            return redirect(url_for("login"))
        me = g.user["id"]
        if g.user["role"] == "admin":
            users = many("SELECT * FROM users WHERE active=1 AND role!='admin' ORDER BY role, full_name")
            return render_template("admin.html", users=users)
        if g.user["role"] == "teacher":
            classes = many("""SELECT c.*, COUNT(e.student_id) AS students,
                (SELECT id FROM sessions s WHERE s.class_id=c.id AND ended_at IS NULL) AS open_session
                FROM classes c LEFT JOIN enrollments e ON e.class_id=c.id
                WHERE teacher_id=? GROUP BY c.id ORDER BY code""", me)
            return render_template("teacher.html", classes=classes)
        classes = many("""SELECT c.*, u.full_name AS teacher,
            EXISTS(SELECT 1 FROM enrollments e WHERE e.class_id=c.id AND e.student_id=?) AS joined
            FROM classes c JOIN users u ON u.id=c.teacher_id ORDER BY code""", me)
        summary = [r for r in gold("student_summary") if r["student_id"] == me]
        faces = one("SELECT COUNT(*) FROM faces WHERE student_id=?", me)[0]
        return render_template("student.html", classes=classes, summary=summary, faces=faces, view=view)

    @app.post("/admin/users/<int:user_id>")
    @need("admin")
    def edit_user(user_id):
        user = one("SELECT * FROM users WHERE id=? AND active=1 AND role!='admin'", user_id) or abort(404)
        name = request.form.get("full_name", "").strip()
        number, uid = None, None
        if user["role"] == "student":
            number = request.form.get("student_number", "").strip().upper()
            uid = clean_uid(request.form.get("card_uid"))
        if not name or (user["role"] == "student" and (not number or not UID.fullmatch(uid))):
            flash("Name, student number and a valid card number are needed.")
        else:
            try:
                with con():
                    con().execute("UPDATE users SET full_name=?, department=?, student_number=?, card_uid=? WHERE id=?",
                                  (name, request.form.get("department", "").strip(), number, uid, user_id))
                db.export_reference()
                flash("Saved.")
            except sqlite3.IntegrityError:
                flash("That student number or card belongs to someone else.")
        return redirect(url_for("dashboard"))

    @app.post("/admin/users/<int:user_id>/remove")
    @need("admin")
    def remove_user(user_id):
        # Kept as an inactive record so past attendance stays correct. Face data is erased.
        with con():
            changed = con().execute("UPDATE users SET active=0, card_uid=NULL, email='removed-' || id "
                                    "WHERE id=? AND role!='admin'", (user_id,)).rowcount
            con().execute("DELETE FROM faces WHERE student_id=?", (user_id,))
        if not changed:
            abort(404)
        db.export_reference()
        flash("Account removed and face data deleted.")
        return redirect(url_for("dashboard"))

    @app.post("/classes")
    @need("teacher")
    def new_class():
        code = request.form.get("code", "").strip().upper()
        name = request.form.get("name", "").strip()
        late = request.form.get("late_after_min", type=int)
        if not code or not name or late is None or not 0 <= late <= 180:
            flash("Enter a code, a name and a late limit from 0 to 180 minutes.")
        else:
            try:
                with con():
                    con().execute("INSERT INTO classes(code,name,teacher_id,late_after_min) VALUES(?,?,?,?)",
                                  (code, name, g.user["id"], late))
            except sqlite3.IntegrityError:
                flash("That class code is already used.")
        return redirect(url_for("dashboard"))

    @app.post("/classes/<int:class_id>/join")
    @need("student")
    def join(class_id):
        if not one("SELECT 1 FROM classes WHERE id=?", class_id):
            abort(404)
        with con():
            con().execute("INSERT OR IGNORE INTO enrollments VALUES(?,?)", (class_id, g.user["id"]))
        return redirect(url_for("dashboard", view="classes"))

    def own_class(class_id):
        return one("SELECT * FROM classes WHERE id=? AND teacher_id=?", class_id, g.user["id"]) or abort(404)

    @app.post("/classes/<int:class_id>/start")
    @need("teacher")
    def start(class_id):
        own_class(class_id)
        row = one("SELECT id FROM sessions WHERE class_id=? AND ended_at IS NULL", class_id)
        if row:
            return redirect(url_for("kiosk", session_id=row["id"]))
        with con():
            mode = request.form.get("mode", "both")
            if mode not in ("both", "rfid", "face"):
                abort(400)
            sid = con().execute("INSERT INTO sessions(class_id,started_at,mode) VALUES(?,?,?)",
                                (class_id, now(), mode)).lastrowid
        return redirect(url_for("kiosk", session_id=sid))

    # ---------- kiosk ----------
    def open_session(session_id):
        return one("""SELECT s.*, c.code, c.name, c.late_after_min FROM sessions s JOIN classes c ON c.id=s.class_id
            WHERE s.id=? AND c.teacher_id=? AND s.ended_at IS NULL""", session_id, g.user["id"]) or abort(404)

    @app.get("/kiosk/<int:session_id>")
    @need("teacher")
    def kiosk(session_id):
        s = open_session(session_id)
        roster = many("""SELECT u.full_name, u.card_uid FROM enrollments e JOIN users u ON u.id=e.student_id
            WHERE e.class_id=? ORDER BY u.full_name""", s["class_id"])
        pending_tap.clear()
        return render_template("kiosk.html", s=s, roster=roster)

    @app.post("/kiosk/<int:session_id>/end")
    @need("teacher")
    def end(session_id):
        open_session(session_id)
        with con():
            con().execute("UPDATE sessions SET ended_at=? WHERE id=?", (now(), session_id))
        db.export_reference()
        flash("Session ended. Open Reports and refresh to see it.")
        return redirect(url_for("dashboard"))

    @app.post("/kiosk/<int:session_id>/check")
    @need("teacher")
    def check(session_id):
        s = open_session(session_id)
        body = request.get_json(silent=True) or {}
        if body.get("challenge"):
            return answer_challenge(session_id, body)
        mode = s["mode"]
        uid = clean_uid(str(body.get("card_uid", "")))
        simulate = body.get("simulate") if config.DEMO_MODE else None
        if simulate not in ("match", "mismatch"):
            simulate = None
        score, why, student = None, "", None
        turn = None  # set when a real camera picture was checked
        try:
            if mode == "face" and not (simulate and uid):
                # No card: find the closest enrolled face in this class.
                probe, turn = face.analyse(face.decode(str(body.get("photo", ""))))
                faces = {}
                for r in many("""SELECT f.student_id, f.embedding FROM faces f JOIN enrollments e
                        ON e.student_id=f.student_id WHERE e.class_id=?""", s["class_id"]):
                    faces.setdefault(r["student_id"], []).append(r["embedding"])
                scores = {sid: face.best_score(probe, stored) for sid, stored in faces.items()}
                best = max(scores, key=scores.get, default=None)
                if best is None or scores[best] < MATCH_THRESHOLD:
                    return jsonify(ok=False, title="Not marked", why="Face not recognised in this class.")
                student, score = one("SELECT * FROM users WHERE id=?", best), scores[best]
                uid = student["card_uid"]
            else:
                if not UID.fullmatch(uid):
                    return jsonify(ok=False, title="Not marked", why="That is not a valid card number.")
                student = one("SELECT * FROM users WHERE card_uid=? AND active=1", uid)
                if not student:
                    why = "Card isn't registered."
                elif not one("SELECT 1 FROM enrollments WHERE class_id=? AND student_id=?", s["class_id"], student["id"]):
                    why = "Not in this class."
                elif mode != "rfid":
                    stored = [r[0] for r in many("SELECT embedding FROM faces WHERE student_id=?", student["id"])]
                    # Anyone with face photos is always really checked. The demo
                    # pretence is only for the sample students, who have none.
                    if stored:
                        probe, turn = face.analyse(face.decode(str(body.get("photo", ""))))
                        score = face.best_score(probe, stored)
                    elif simulate:
                        score = 0.8 if simulate == "match" else 0.1
                    else:
                        why = "No face photos on file for this student."
                    if score is not None and score < MATCH_THRESHOLD:
                        why = "Face doesn't match card."
        except face.FaceError as e:
            return jsonify(ok=False, title="Try again", why=str(e))  # nothing to record

        key = (str(config.DATA_DIR), session_id, student["id"] if student else None)
        if body.get("auto") and student and not why:
            seen = in_view.get(key)
            if seen and time.monotonic() - seen < AWAY_SECONDS:  # still standing there
                in_view[key] = time.monotonic()
                return jsonify(ok=True, title="Already checked in", why="", name=student["full_name"], quiet=True)

        if turn is not None and not why:
            # A photograph can match a face but cannot turn its head when asked.
            if abs(turn) > FACING:
                return jsonify(ok=False, title="Try again", why="Look straight at the camera first.")
            for old in [k for k, v in challenges.items() if time.monotonic() > v["until"] + 60]:
                del challenges[old]
            cid, direction = uuid.uuid4().hex, secrets.choice(["left", "right"])
            challenges[cid] = {"session_id": session_id, "student_id": student["id"], "name": student["full_name"],
                               "uid": uid, "score": score, "start": turn, "direction": direction,
                               "auto": bool(body.get("auto")), "until": time.monotonic() + TURN_SECONDS}
            return jsonify(ok=False, challenge=cid, direction=direction, name=student["full_name"],
                           title=f"Turn your head {direction}")

        return finish(session_id, uid, student["id"] if student else None,
                      student["full_name"] if student else "Unknown card", score, why)

    def answer_challenge(session_id, body):
        cid = str(body.get("challenge"))
        ch = challenges.get(cid)
        if not ch or ch["session_id"] != session_id:
            return jsonify(ok=False, title="Try again", why="That check expired. Start again.")
        passed = False
        if time.monotonic() <= ch["until"]:
            try:
                probe, turn = face.analyse(face.decode(str(body.get("photo", ""))))
            except face.FaceError:
                return jsonify(pending=True)
            sign = 1 if ch["direction"] == "left" else -1
            stored = [r[0] for r in many("SELECT embedding FROM faces WHERE student_id=?", ch["student_id"])]
            passed = bool(stored) and sign * (turn - ch["start"]) >= TURNED \
                and face.best_score(probe, stored) >= MATCH_THRESHOLD  # still the same person
            if not passed:
                return jsonify(pending=True)
        del challenges[cid]
        key = (str(config.DATA_DIR), session_id, ch["student_id"])
        if ch["auto"]:  # after a failure, wait a little before the camera asks again
            in_view[key] = time.monotonic() - (0 if passed else AWAY_SECONDS - 15)
        return finish(session_id, ch["uid"], ch["student_id"], ch["name"], ch["score"],
                      "" if passed else "Head turn not seen.", liveness="passed" if passed else "failed")

    def finish(session_id, uid, student_id, name, score, why, liveness=None):
        at = now()
        db.record_scan({"event_id": uuid.uuid4().hex, "scanned_at": at, "card_uid": uid,
                        "session_id": session_id, "device_id": "kiosk", "student_id": student_id,
                        "liveness": liveness,
                        "face_score": None if score is None else round(score, 4)})
        if why:
            return jsonify(ok=False, title="Not marked", why=why, name=name)
        title = "Checked in"
        mark = one("SELECT arrived_at FROM marks WHERE session_id=? AND student_id=?", session_id, student_id)
        if not mark:
            with con():
                con().execute("INSERT INTO marks VALUES(?,?,?)", (session_id, student_id, at))
        else:
            stayed = datetime.fromisoformat(at) - datetime.fromisoformat(mark["arrived_at"])
            title = "Departure recorded" if stayed.total_seconds() >= 600 else "Already checked in"
        return jsonify(ok=True, title=title, why="", name=name)

    @app.post("/api/tap")
    def api_tap():
        """Called by bridge/serial_bridge.py when the Arduino reads a card."""
        if not secrets.compare_digest(request.headers.get("X-Device-Token", "").encode(), config.DEVICE_TOKEN.encode()):
            abort(403)
        uid = clean_uid(str((request.get_json(silent=True) or {}).get("card_uid", "")))
        if not UID.fullmatch(uid):
            abort(400)
        pending_tap.update(card_uid=uid, at=time.time())
        return jsonify(received=uid)

    @app.get("/kiosk/pending")
    @need("teacher")
    def pending():
        fresh = pending_tap and time.time() - pending_tap["at"] < 10
        uid = pending_tap.get("card_uid") if fresh else None
        pending_tap.clear()
        return jsonify(card_uid=uid)

    # ---------- reports ----------
    @app.get("/reports")
    @need("teacher")
    def reports():
        codes = {r["code"] for r in many("SELECT code FROM classes WHERE teacher_id=?", g.user["id"])}
        mine = lambda name: [r for r in gold(name) if r["code"] in codes]
        return render_template(
            "reports.html",
            daily=sorted(mine("class_daily"), key=lambda r: (r["session_date"], r["code"]), reverse=True),
            students=sorted(mine("student_summary"), key=lambda r: (r["code"], r["attendance_pct"])),
            refused=sorted(mine("refused_scans"), key=lambda r: r["scanned_at"], reverse=True)[:50])

    @app.post("/reports/refresh")
    @need("teacher")
    def refresh():
        error = refresh_lakehouse()
        flash(f"The pipeline failed: {error}" if error else "Reports are up to date.")
        return redirect(url_for("reports"))

    return app
