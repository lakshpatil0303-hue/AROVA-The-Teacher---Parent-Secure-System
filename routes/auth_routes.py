import re
import traceback

from flask import Blueprint, render_template, request, redirect, session, url_for, flash, jsonify

from Database.models import db, Parent, Teacher
from config.config import Config
from services import sms_service, face_service, face_login, otp_store, rate_limit, imaging

auth_bp = Blueprint("auth", __name__)

PHONE_RE = re.compile(r"\d{10}")


# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
def _decode_frame(data):
    """Decodes a browser-sent data-URL JPEG into a BGR frame, or None if the
    image is missing/empty/corrupt/oversized (e.g. the camera hadn't produced a
    frame yet and the browser sent "data:,"). See services/imaging.py."""
    return imaging.decode_data_url((data or {}).get("image", "") if isinstance(data, dict) else "")


def _client_ip():
    return request.remote_addr or ""


def _too_many_sms(ip):
    """Per-address ceiling on how many OTP texts one visitor can trigger (stops
    SMS-bombing many different numbers; the per-number limit stays as well)."""
    key = f"otp_ip:{ip}"
    if rate_limit.blocked(key, 10, 600):
        return True
    rate_limit.hit(key)
    return False


def _start_session(**fields):
    """Begins a fresh authenticated session. Clearing first discards any
    pre-login state and prevents session fixation."""
    session.clear()
    session.update(fields)
    session.permanent = True


def _registration_in_progress():
    """True only for someone who has entered their details AND passed the OTP."""
    return bool(session.get("pending_phone") and session.get("pending_name") and session.get("otp_verified"))


# ----------------------------------------------------------------------------
# Parent login: phone number -> face scan (identity + head-turn liveness)
# ----------------------------------------------------------------------------
@auth_bp.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        phone = (request.form.get("phone") or "").strip()

        if not PHONE_RE.fullmatch(phone):
            flash("Enter valid 10-digit phone number", "error")
            return redirect(url_for("auth.login"))

        parent = Parent.query.filter_by(phone=phone).first()

        if parent:
            if face_login.is_locked(phone, _client_ip()):
                flash(f"Too many failed face checks. Try again in about {face_login.lock_minutes(phone, _client_ip())} minute(s).", "error")
                return redirect(url_for("auth.login"))

            if not face_service.has_enrollment(phone):
                flash("No face data is stored for this account. Ask an admin to remove the account, then register again.", "error")
                return redirect(url_for("auth.login"))

            # NOT signed in yet. Only remember which number is attempting a
            # face check; role/id/face_verified are set solely after the face
            # check succeeds (see verify_face), so no protected page can be
            # reached by typing a phone number.
            session.clear()
            session["login_phone"] = phone
            return redirect(url_for("auth.face_scan"))

        if Teacher.query.filter_by(phone=phone).first():
            flash("That number belongs to a teacher account. Teachers sign in with their Teacher ID and password.", "error")
            return redirect(url_for("auth.teacher_login"))

        flash("Phone number not registered", "error")
        return redirect(url_for("auth.login"))

    return render_template("login.html")


@auth_bp.route("/face-scan")
def face_scan():

    if not session.get("login_phone"):
        return redirect(url_for("auth.login"))

    return render_template("face_scan.html")


@auth_bp.route("/face-scan/new", methods=["POST"])
def face_scan_new():
    """Starts a fresh verification attempt (called each time the person presses Start)."""

    phone = session.get("login_phone")
    if not phone:
        return jsonify({"ok": False, "message": "Session expired — please sign in again.",
                        "redirect": url_for("auth.login")}), 401

    if face_login.is_locked(phone, _client_ip()):
        return jsonify({"ok": False,
                        "message": f"Too many failed attempts. Try again in about {face_login.lock_minutes(phone, _client_ip())} minute(s)."})

    if not face_service.has_enrollment(phone):
        return jsonify({"ok": False, "message": "No face data for this account. Ask an admin to remove it, then register again."})

    session["login_token"] = face_login.start(phone, _client_ip())
    return jsonify({"ok": True})


@auth_bp.route("/verify-face", methods=["POST"])
def verify_face():

    phone = session.get("login_phone")
    token = session.get("login_token")

    if not phone or not token:
        return jsonify({"status": "expired", "message": "Session expired — please sign in again.",
                        "redirect": url_for("auth.login")}), 401

    frame = _decode_frame(request.get_json(silent=True))
    if frame is None:
        return jsonify({"status": "continue", "message": "Camera frame was empty — retrying…",
                        "phase": None, "progress": None})

    result = face_login.step(token, phone, frame)

    if result["status"] == "success":
        parent = Parent.query.filter_by(phone=phone).first()
        if parent is None:
            return jsonify({"status": "expired", "message": "Account no longer exists.",
                            "redirect": url_for("auth.login")}), 401

        # The ONLY place a parent becomes signed in.
        _start_session(role="parent", id=parent.id, name=parent.name,
                       phone=parent.phone, face_verified=True)
        print(f"[verify] phone={phone} VERIFIED — parent signed in", flush=True)
        result["redirect"] = url_for("parent.parent_dashboard")

    elif result["status"] in ("failed", "expired"):
        session.pop("login_token", None)

    return jsonify(result)


# ----------------------------------------------------------------------------
# Teacher auth (Teacher ID + password; admin approval required)
# ----------------------------------------------------------------------------
@auth_bp.route("/teacher-login", methods=["GET", "POST"])
def teacher_login():

    if request.method == "POST":

        teacher_id = (request.form.get("teacher_id") or "").strip()
        password = request.form.get("password") or ""

        limit_key = f"tlogin:{request.remote_addr}:{teacher_id}"
        if rate_limit.blocked(limit_key, 8, 600):
            flash("Too many failed attempts. Please wait a few minutes and try again.", "error")
            return redirect(url_for("auth.teacher_login"))

        teacher = Teacher.query.filter_by(teacher_id=teacher_id).first()

        # One message for both "no such ID" and "wrong password" so the form
        # can't be used to discover which teacher IDs exist.
        if not teacher or not teacher.check_password(password):
            rate_limit.hit(limit_key)
            flash("Invalid ID or password", "error")
            return redirect(url_for("auth.teacher_login"))

        if not teacher.approved:
            flash("Your account is pending admin approval", "error")
            return redirect(url_for("auth.teacher_login"))

        rate_limit.reset(limit_key)
        _start_session(role="teacher", id=teacher.id, name=teacher.name, phone=teacher.phone)
        return redirect(url_for("teacher.teacher_dashboard"))

    return render_template("teacher_login.html")


@auth_bp.route("/teacher-register", methods=["GET", "POST"])
def teacher_register():

    if request.method == "POST":

        teacher_id = (request.form.get("teacher_id") or "").strip()
        name = (request.form.get("name") or "").strip()
        phone = (request.form.get("phone") or "").strip()
        password = request.form.get("password") or ""

        if not teacher_id or not name or not phone or len(password) < 6:
            flash("Fill in every field. Password must be at least 6 characters.", "error")
            return redirect(url_for("auth.teacher_register"))

        if not PHONE_RE.fullmatch(phone):
            flash("Enter a valid 10-digit phone number", "error")
            return redirect(url_for("auth.teacher_register"))

        if len(teacher_id) > 30 or len(name) > 100 or len(password) > 200:
            flash("One of the fields is too long", "error")
            return redirect(url_for("auth.teacher_register"))

        reg_key = f"treg:{_client_ip()}"
        if rate_limit.blocked(reg_key, 5, 3600):
            flash("Too many registrations from this address. Please try again later.", "error")
            return redirect(url_for("auth.teacher_register"))
        rate_limit.hit(reg_key)

        if Teacher.query.filter_by(teacher_id=teacher_id).first():
            flash("Teacher ID already exists", "error")
            return redirect(url_for("auth.teacher_register"))

        if Teacher.query.filter_by(phone=phone).first():
            flash("Phone already used", "error")
            return redirect(url_for("auth.teacher_register"))

        teacher = Teacher(teacher_id=teacher_id, name=name, phone=phone, approved=False)
        teacher.set_password(password)

        db.session.add(teacher)
        db.session.commit()

        flash("Registration submitted. An admin must approve your account before you can log in.", "success")
        return redirect(url_for("auth.teacher_login"))

    return render_template("teacher_register.html")


@auth_bp.route("/teacher-forgot-password", methods=["GET", "POST"])
def teacher_forgot_password():

    if request.method == "POST":
        teacher_id = (request.form.get("teacher_id") or "").strip()
        phone = (request.form.get("phone") or "").strip()

        teacher = Teacher.query.filter_by(teacher_id=teacher_id, phone=phone).first()

        if not teacher:
            flash("No teacher found with that ID and phone number", "error")
            return redirect(url_for("auth.teacher_forgot_password"))

        send_key = f"otp_send:{phone}"
        if rate_limit.blocked(send_key, 3, 600) or _too_many_sms(_client_ip()):
            flash("Too many codes requested. Please wait a few minutes.", "error")
            return redirect(url_for("auth.teacher_forgot_password"))
        rate_limit.hit(send_key)

        code = otp_store.issue("teacher_reset", teacher_id)
        session["reset_teacher_id"] = teacher_id
        sms_service.send_otp(phone, code)

        return render_template("teacher_reset_password.html", demo_otp=code if Config.DEMO_MODE else None)

    return render_template("teacher_forgot_password.html")


@auth_bp.route("/teacher-reset-password", methods=["POST"])
def teacher_reset_password():

    teacher_id = session.get("reset_teacher_id")
    otp = request.form.get("otp")
    new_password = request.form.get("new_password") or ""

    if not teacher_id or not otp_store.verify("teacher_reset", teacher_id, otp):
        flash("Wrong or expired OTP", "error")
        return redirect(url_for("auth.teacher_forgot_password"))

    teacher = Teacher.query.filter_by(teacher_id=teacher_id).first()

    if not teacher or len(new_password) < 6:
        flash("Something went wrong — password must be at least 6 characters. Request a new code.", "error")
        return redirect(url_for("auth.teacher_forgot_password"))

    teacher.set_password(new_password)
    db.session.commit()

    session.pop("reset_teacher_id", None)

    flash("Password updated — you can log in now", "success")
    return redirect(url_for("auth.teacher_login"))


# ----------------------------------------------------------------------------
# Parent registration: details -> OTP -> face capture
# ----------------------------------------------------------------------------
@auth_bp.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":
        name = (request.form.get("full_name") or "").strip()
        phone = (request.form.get("phone") or "").strip()

        if not name or len(name) > 100:
            flash("Enter your name", "error")
            return redirect(url_for("auth.register"))

        if not PHONE_RE.fullmatch(phone):
            flash("Enter a valid 10-digit phone number", "error")
            return redirect(url_for("auth.register"))

        if Parent.query.filter_by(phone=phone).first():
            flash("Already registered. If face setup never finished for this number, ask an admin to remove the account, then register again.", "error")
            return redirect(url_for("auth.register"))

        send_key = f"otp_send:{phone}"
        if rate_limit.blocked(send_key, 3, 600) or _too_many_sms(_client_ip()):
            flash("Too many codes requested. Please wait a few minutes.", "error")
            return redirect(url_for("auth.register"))
        rate_limit.hit(send_key)

        code = otp_store.issue("register", phone)

        session.clear()
        session["pending_name"] = name
        session["pending_phone"] = phone
        session["otp_verified"] = False

        sms_service.send_otp(phone, code)

        if Config.DEMO_MODE:
            # Demo mode deliberately shows the code on the next page.
            session["demo_otp"] = code

        return redirect(url_for("auth.verify_otp"))

    return render_template("register.html")


@auth_bp.route("/verify-otp", methods=["GET", "POST"])
def verify_otp():

    phone = session.get("pending_phone")
    if not phone:
        return redirect(url_for("auth.register"))

    if request.method == "POST":
        if otp_store.verify("register", phone, request.form.get("otp")):
            session["otp_verified"] = True
            session.pop("demo_otp", None)
            return redirect(url_for("auth.register_face"))

        flash("Wrong or expired OTP", "error")
        return redirect(url_for("auth.verify_otp"))

    return render_template("OTP.html", demo_otp=session.get("demo_otp"))


@auth_bp.route("/register-face", methods=["GET"])
def register_face():

    # Previously only "pending_phone" was checked, which was set BEFORE the
    # OTP - so opening this URL directly skipped OTP verification entirely.
    if not _registration_in_progress():
        return redirect(url_for("auth.register"))

    face_service.reset_pending(session["pending_phone"])

    return render_template("face_register.html", samples_needed=face_service.SAMPLES_PER_USER)


@auth_bp.route("/save-face-sample", methods=["POST"])
def save_face_sample():

    if not _registration_in_progress():
        return jsonify({"saved": False, "reason": "no_session",
                        "message": "Registration session expired — please start registration again."}), 400

    phone = session["pending_phone"]

    frame = _decode_frame(request.get_json(silent=True))
    if frame is None:
        print(f"[register] {phone}: empty/corrupt frame from browser", flush=True)
        return jsonify({"saved": False, "reason": "bad_frame",
                        "message": "Camera frame was empty — retrying…",
                        "count": face_service.pending_count(phone), "needed": face_service.SAMPLES_PER_USER})

    result = face_service.add_registration_sample(phone, frame)
    result["needed"] = face_service.SAMPLES_PER_USER

    h, w = frame.shape[:2]
    print(f"[register] {phone}: frame={w}x{h} saved={result['saved']} reason={result['reason']} "
          f"count={result['count']}/{face_service.SAMPLES_PER_USER}", flush=True)

    return jsonify(result)


@auth_bp.route("/finish-face-registration", methods=["POST"])
def finish_face_registration():

    if not _registration_in_progress():
        return jsonify({"success": False, "error": "Registration session expired — please start registration again."}), 400

    phone = session["pending_phone"]
    name = session["pending_name"]

    try:
        if Parent.query.filter_by(phone=phone).first():
            return jsonify({"success": False, "error": "This number is already registered."}), 400

        count = face_service.finalize_enrollment(phone)

        try:
            db.session.add(Parent(name=name, phone=phone))
            db.session.commit()
        except Exception:
            db.session.rollback()
            face_service.delete_enrollment(phone)      # don't leave orphaned face data
            raise

    except ValueError as e:
        # not enough / inconsistent samples — a user-facing problem, not a crash
        return jsonify({"success": False, "error": str(e)}), 400

    except Exception as e:
        print(f"[register] {phone}: FINISH FAILED with {type(e).__name__}: {e}", flush=True)
        traceback.print_exc()
        return jsonify({"success": False, "error": f"Server error while finishing: {type(e).__name__}: {e}"}), 500

    print(f"[register] {phone}: registration complete ({count} face samples stored)", flush=True)

    for k in ("pending_name", "pending_phone", "otp_verified"):
        session.pop(k, None)

    return jsonify({"success": True, "redirect": url_for("auth.registration_success")})


@auth_bp.route("/registration-success")
def registration_success():
    return render_template("success.html")


@auth_bp.route("/logout")
def logout():

    session.clear()

    return redirect(url_for("home"))
