"""Regression tests for the hardening pass (CSRF, lock-out, oversized images,
safe defaults, admin bootstrap, enrolment liveness, validation).

No camera or face photos needed.  Run from the project root:
    python -m unittest tests.test_hardening -v        (or: python -m pytest tests)
"""

import io
import os
import re
import sys
import base64
import tempfile
import subprocess
import unittest

# Isolated database + settings, set BEFORE the app is imported (same pattern as
# test_security; whichever test module imports the app first wins, both are fine).
_tmp = tempfile.mkdtemp()
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(_tmp, "hardening.db"))
os.environ.setdefault("ADMIN_BOOTSTRAP_PASSWORD", "adminpass")
os.environ["DEMO_MODE"] = "false"
os.environ.pop("SECRET_KEY", None)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np                                            # noqa: E402
import cv2                                                    # noqa: E402
from PIL import Image                                         # noqa: E402

from app import app                                           # noqa: E402
from Database.models import db, Parent, Teacher, Admin, Student, Attendance, Notice   # noqa: E402
from services import face_service as fs, face_login, rate_limit, imaging   # noqa: E402
from config import config as cfg                              # noqa: E402

FRAME = np.zeros((480, 640, 3), dtype=np.uint8)
EMB = np.ones(512, dtype=np.float32) / np.sqrt(512)


def fake_face(yaw=0.0):
    kps = np.array([[280, 200], [360, 200], [320 + yaw * 80, 240], [290, 280], [350, 280]], dtype=np.float32)
    return fs.Face((200, 120, 430, 350), 0.95, kps)


def token_from(html):
    m = re.search(r'name="csrf_token" value="([^"]+)"', html) or re.search(r'name="csrf-token" content="([^"]+)"', html)
    assert m, "no CSRF token found in page"
    return m.group(1)


def data_url(img_bytes, mime="image/jpeg"):
    return f"data:{mime};base64," + base64.b64encode(img_bytes).decode()


def jpeg(w, h, mode="RGB", quality=30):
    b = io.BytesIO()
    Image.new(mode, (w, h), 128 if mode == "L" else (120, 120, 120)).save(b, "JPEG", quality=quality)
    return b.getvalue()


# =============================================================================
class CsrfAndAdminActionTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        app.config["CSRF_ENABLED"] = True
        with app.app_context():
            db.create_all()
            adm = Admin(username="hard_admin"); adm.set_password("A-long-admin-pass-1")
            t_pending = Teacher(teacher_id="HP1", name="Pending Hard", phone="8100000001", approved=False)
            t_pending.set_password("secret123")
            t_ok = Teacher(teacher_id="HT1", name="Hard Teacher", phone="8100000002", approved=True)
            t_ok.set_password("secret123")
            db.session.add_all([adm, t_pending, t_ok]); db.session.commit()
            cls.admin_id, cls.pending_id, cls.teacher_id = adm.id, t_pending.id, t_ok.id

    @classmethod
    def tearDownClass(cls):
        app.config["CSRF_ENABLED"] = False

    def setUp(self):
        rate_limit._events.clear()

    def _admin_client(self):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(role="admin", id=self.admin_id, name="hard_admin")
        return c

    # ---- the token itself ----------------------------------------------------
    def test_form_post_without_token_is_rejected(self):
        r = app.test_client().post("/login", data={"phone": "9444400001"})
        self.assertEqual(r.status_code, 400)

    def test_form_post_with_wrong_token_is_rejected(self):
        c = app.test_client()
        c.get("/login")
        r = c.post("/login", data={"phone": "9444400001", "csrf_token": "forged"})
        self.assertEqual(r.status_code, 400)

    def test_form_post_with_valid_token_goes_through(self):
        c = app.test_client()
        tok = token_from(c.get("/login").get_data(as_text=True))
        r = c.post("/login", data={"phone": "9444400001", "csrf_token": tok})
        self.assertNotEqual(r.status_code, 400)

    def test_json_endpoints_need_the_header(self):
        c = app.test_client()
        tok = token_from(c.get("/login").get_data(as_text=True))
        r = c.post("/face-scan/new")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["status"], "expired")              # the camera page understands this
        r = c.post("/face-scan/new", headers={"X-CSRF-Token": tok})
        self.assertEqual(r.status_code, 401)                             # got past CSRF, no login_phone yet

    def test_every_form_in_the_app_carries_a_token(self):
        tpl = os.path.join(ROOT, "templates")
        for name in os.listdir(tpl):
            html = open(os.path.join(tpl, name), encoding="utf-8").read()
            for form in re.findall(r"<form[^>]*method=\"POST\"[^>]*>.*?</form>", html, re.S | re.I):
                self.assertIn("csrf_token", form, f"{name}: a POST form has no CSRF token")

    # ---- admin / notice actions ------------------------------------------------
    def test_admin_destructive_links_are_not_get_any_more(self):
        c = self._admin_client()
        with app.app_context():
            p = Parent(name="Del Me", phone="9555500001"); db.session.add(p); db.session.commit(); pid = p.id
        for path in (f"/admin/delete-parent/{pid}", f"/admin/approve-teacher/{self.pending_id}",
                     f"/admin/reject-teacher/{self.pending_id}", f"/admin/delete-teacher/{self.teacher_id}",
                     f"/admin/reset-teacher-password/{self.teacher_id}"):
            self.assertEqual(c.get(path).status_code, 405, path)
        with app.app_context():
            self.assertIsNotNone(db.session.get(Parent, pid))            # still there after the GETs

    def test_admin_post_needs_the_token_then_works(self):
        c = self._admin_client()
        with app.app_context():
            p = Parent(name="Del Me 2", phone="9555500002"); db.session.add(p); db.session.commit(); pid = p.id
        self.assertEqual(c.post(f"/admin/delete-parent/{pid}").status_code, 400)
        with app.app_context():
            self.assertIsNotNone(db.session.get(Parent, pid))
        tok = token_from(c.get("/admin/dashboard").get_data(as_text=True))
        r = c.post(f"/admin/delete-parent/{pid}", data={"csrf_token": tok})
        self.assertEqual(r.status_code, 302)
        with app.app_context():
            self.assertIsNone(db.session.get(Parent, pid))

    def test_admin_dashboard_renders_post_forms_for_every_action(self):
        html = self._admin_client().get("/admin/dashboard").get_data(as_text=True)
        self.assertIn("/admin/approve-teacher/", html)
        self.assertNotRegex(html, r'<a href="[^"]*/admin/(approve|reject|delete|reset)')
        self.assertGreaterEqual(html.count('name="csrf_token"'), 3)

    def test_notice_delete_is_post_only(self):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(role="teacher", id=self.teacher_id, name="Hard Teacher", phone="8100000002")
        with app.app_context():
            n = Notice(message="x"); db.session.add(n); db.session.commit(); nid = n.id
        self.assertEqual(c.get(f"/teacher/delete-notice/{nid}").status_code, 405)
        tok = token_from(c.get("/teacher/notices").get_data(as_text=True))
        self.assertEqual(c.post(f"/teacher/delete-notice/{nid}", data={"csrf_token": tok}).status_code, 302)
        with app.app_context():
            self.assertIsNone(db.session.get(Notice, nid))


# =============================================================================
class ResponseHeaderAndAssetTests(unittest.TestCase):

    def test_security_headers_present(self):
        h = app.test_client().get("/").headers
        self.assertEqual(h["X-Frame-Options"], "DENY")
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertIn("frame-ancestors 'none'", h["Content-Security-Policy"])
        self.assertIn("camera=(self)", h["Permissions-Policy"])

    def test_no_third_party_scripts_and_local_copies_are_served(self):
        tpl = os.path.join(ROOT, "templates")
        for name in os.listdir(tpl):
            html = open(os.path.join(tpl, name), encoding="utf-8").read()
            self.assertNotRegex(html, r'<script[^>]+src="https?://', f"{name} loads a remote script")
        c = app.test_client()
        for f in ("socket.io.min.js", "chart.umd.js"):
            self.assertEqual(c.get(f"/static/js/{f}").status_code, 200, f)


# =============================================================================
class LockoutTests(unittest.TestCase):
    """A stranger who knows a parent's phone must not be able to lock the parent out."""
    PHONE = "9666600001"

    def setUp(self):
        self._saved = (fs.detect_faces, fs.liveness_scores, fs.embed_face, fs.match_score,
                       fs.load_enrollment, fs.LIVENESS_ENABLED, face_login.TOTAL_TIMEOUT)
        self.match = 0.0                                        # the person in front of the camera is NOT the parent
        self.faces = [fake_face(0.0)]
        fs.detect_faces = lambda frame: list(self.faces)
        fs.liveness_scores = lambda frame, face: np.array([0.0, 1.0, 0.0])
        fs.embed_face = lambda frame, face: (EMB, 100.0)
        fs.match_score = lambda emb, enrolled: self.match
        fs.load_enrollment = lambda phone: EMB[None, :]
        fs.LIVENESS_ENABLED = True
        rate_limit._events.clear()

    def tearDown(self):
        (fs.detect_faces, fs.liveness_scores, fs.embed_face, fs.match_score, fs.load_enrollment,
         fs.LIVENESS_ENABLED, face_login.TOTAL_TIMEOUT) = self._saved

    def _failed_attempt(self, ip):
        token = face_login.start(self.PHONE, ip)
        for _ in range(face_login.MAX_MISMATCH_FRAMES + 1):
            r = face_login.step(token, self.PHONE, FRAME)
            if r["status"] == "failed":
                return r
        self.fail("attempt never failed")

    def test_stranger_locks_only_their_own_address(self):
        for _ in range(face_login.MAX_FAILED_ATTEMPTS):
            self._failed_attempt("203.0.113.9")
        self.assertTrue(face_login.is_locked(self.PHONE, "203.0.113.9"))
        self.assertFalse(face_login.is_locked(self.PHONE, "198.51.100.7"))   # the real parent, elsewhere

    def test_idle_attempts_without_a_face_never_count(self):
        self.faces = []                                         # camera sees nobody
        face_login.TOTAL_TIMEOUT = -1                           # every attempt times out immediately
        for _ in range(25):
            token = face_login.start(self.PHONE, "203.0.113.9")
            self.assertEqual(face_login.step(token, self.PHONE, FRAME)["status"], "failed")
        self.assertFalse(face_login.is_locked(self.PHONE, "203.0.113.9"))

    def test_matching_face_that_cannot_turn_does_count(self):
        """A photo that passes the identity check but can't do the head turn."""
        self.match = 1.0
        token = face_login.start(self.PHONE, "203.0.113.9")
        for _ in range(face_login.CENTER_FRAMES):
            face_login.step(token, self.PHONE, FRAME)
        self.assertEqual(face_login._states[token]["phase"], "turn")
        face_login._states[token]["created"] -= face_login.TOTAL_TIMEOUT + 5
        self.assertEqual(face_login.step(token, self.PHONE, FRAME)["status"], "failed")
        self.assertEqual(rate_limit.count(face_login.lock_key(self.PHONE, "203.0.113.9"), 600), 1)

    def test_distributed_guessing_still_hits_the_per_phone_ceiling(self):
        for _ in range(face_login.GLOBAL_MAX_FAILED):
            rate_limit.hit(face_login.global_key(self.PHONE))
        self.assertTrue(face_login.is_locked(self.PHONE, "192.0.2.55"))

    def test_success_clears_the_counters(self):
        self.match = 1.0
        rate_limit.hit(face_login.lock_key(self.PHONE, "203.0.113.9"))
        token = face_login.start(self.PHONE, "203.0.113.9")
        status = None
        for _ in range(40):
            yaw = 0.0
            st = face_login._states.get(token)
            if st and st["phase"] == "turn":
                yaw = 0.5 if st["direction"] == "left" else -0.5
            self.faces = [fake_face(yaw)]
            status = face_login.step(token, self.PHONE, FRAME)["status"]
            if status == "success":
                break
        self.assertEqual(status, "success")
        self.assertEqual(rate_limit.count(face_login.lock_key(self.PHONE, "203.0.113.9"), 600), 0)


# =============================================================================
class ImageGuardTests(unittest.TestCase):

    def test_normal_webcam_frame_is_accepted(self):
        img = imaging.decode_data_url(data_url(jpeg(640, 480)))
        self.assertIsNotNone(img)
        self.assertEqual(img.shape, (480, 640, 3))

    def test_png_is_accepted(self):
        b = io.BytesIO(); Image.new("RGB", (320, 240), (1, 2, 3)).save(b, "PNG")
        self.assertIsNotNone(imaging.decode_data_url(data_url(b.getvalue(), "image/png")))

    def test_decompression_bomb_is_refused_without_decoding(self):
        bomb = jpeg(9000, 9000, mode="L", quality=10)           # 81 megapixels, tiny file
        self.assertLess(len(bomb), 4 * 1024 * 1024)             # would pass the request-size limit
        self.assertIsNone(imaging.decode_data_url(data_url(bomb)))

    def test_junk_is_refused(self):
        gif = io.BytesIO(); Image.new("P", (64, 64)).save(gif, "GIF")
        for bad in (None, "", "data:,", "data:image/jpeg;base64,", data_url(b"not an image"),
                    data_url(gif.getvalue(), "image/gif"), data_url(jpeg(10, 10)), 12345):
            self.assertIsNone(imaging.decode_data_url(bad), repr(bad)[:40])

    def test_routes_use_the_guard(self):
        from routes import auth_routes
        self.assertIsNone(auth_routes._decode_frame({"image": data_url(jpeg(9000, 9000, "L", 10))}))
        self.assertIsNone(auth_routes._decode_frame(None))
        self.assertIsNone(auth_routes._decode_frame("not a dict"))


# =============================================================================
class EnrolmentLivenessTests(unittest.TestCase):
    PHONE = "9777700001"

    def setUp(self):
        self._saved = (fs.detect_faces, fs.liveness_scores, fs.embed_face, fs.LIVENESS_ENABLED)
        self.real = 1.0
        fs.detect_faces = lambda frame: [fake_face(0.0)]
        fs.liveness_scores = lambda frame, face: np.array([(1 - self.real) / 2, self.real, (1 - self.real) / 2])
        fs.embed_face = lambda frame, face: (EMB, 100.0)
        fs.LIVENESS_ENABLED = True
        fs.reset_pending(self.PHONE)

    def tearDown(self):
        fs.detect_faces, fs.liveness_scores, fs.embed_face, fs.LIVENESS_ENABLED = self._saved
        fs.reset_pending(self.PHONE)

    def test_photo_is_not_enrolled(self):
        self.real = 0.3
        r = fs.add_registration_sample(self.PHONE, FRAME)
        self.assertFalse(r["saved"]); self.assertEqual(r["reason"], "not_live"); self.assertEqual(r["count"], 0)

    def test_live_face_is_enrolled(self):
        r = fs.add_registration_sample(self.PHONE, FRAME)
        self.assertTrue(r["saved"]); self.assertEqual(r["count"], 1)


# =============================================================================
class ConfigAndBootstrapTests(unittest.TestCase):

    def test_inline_comments_and_junk_in_env_values_are_tolerated(self):
        os.environ["_T_INT"] = "120        # idle timeout"; os.environ["_T_BOOL"] = "true   # yes"
        os.environ["_T_BAD"] = "abc"
        try:
            self.assertEqual(cfg.env_int("_T_INT", 5), 120)
            self.assertTrue(cfg.env_bool("_T_BOOL", False))
            self.assertEqual(cfg.env_int("_T_BAD", 7), 7)
            self.assertFalse(cfg.env_bool("_T_UNSET_XYZ", False))
            self.assertEqual(cfg._clean('"quoted"'), "quoted")
        finally:
            for k in ("_T_INT", "_T_BOOL", "_T_BAD"):
                os.environ.pop(k, None)

    def test_placeholder_admin_passwords_are_recognised(self):
        for v in ("change-this-immediately", "Change-This-Anything", "admin", "password", "", "  "):
            self.assertTrue(cfg.is_placeholder_admin_password(v), v)
        self.assertFalse(cfg.is_placeholder_admin_password("k3Y-9fZ!long-and-random"))

    def test_relative_sqlite_path_detection(self):
        self.assertTrue(cfg._is_relative_sqlite("sqlite:///arova.db"))
        self.assertFalse(cfg._is_relative_sqlite("sqlite:////app/data/arova.db"))
        self.assertFalse(cfg._is_relative_sqlite("sqlite:///:memory:"))

    def test_shipped_env_files_are_safe_by_default(self):
        def parse(path):
            out = {}
            for line in open(os.path.join(ROOT, "config", path), encoding="utf-8"):
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.rstrip("\n").split("=", 1); out[k] = v
            return out
        for name in ("secrets.env", "secrets.env.example"):
            env = parse(name)
            self.assertEqual(env["DEMO_MODE"], "false", name)
            self.assertEqual(env["DATABASE_URL"], "sqlite:////app/data/arova.db", name)
            self.assertEqual(env["ADMIN_BOOTSTRAP_PASSWORD"], "", name)
            for k, v in env.items():
                self.assertNotIn(" #", v, f"{name}: {k} has an inline comment (docker --env-file keeps it)")
        self.assertGreaterEqual(len(parse("secrets.env")["SECRET_KEY"]), 40)
        self.assertNotIn("change-this", parse("secrets.env")["SECRET_KEY"])

    def test_docker_forces_database_under_app_data(self):
        code = ("from config import config as c; "
                "print(c.Config.SQLALCHEMY_DATABASE_URI, c.DB_PATH_AUTOFIXED)")
        env = dict(os.environ, AROVA_IN_DOCKER="1", DATABASE_URL="sqlite:///arova.db")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True).stdout.strip()
        self.assertEqual(out, "sqlite:////app/data/arova.db True")

    def test_blank_or_placeholder_admin_password_is_never_used(self):
        db_path = os.path.join(tempfile.mkdtemp(), "boot.db")
        script = ("import os; os.environ['AROVA_SKIP_PRELOAD']='1'\n"
                  "from app import app\n"
                  "from Database.models import Admin\n"
                  "with app.app_context():\n"
                  "    a = Admin.query.first()\n"
                  "    print('ADMIN', a.username, a.check_password('change-this-immediately'))\n")
        for pw in ("", "change-this-immediately", "short"):
            if os.path.exists(db_path):
                os.remove(db_path)
            env = dict(os.environ, DATABASE_URL="sqlite:///" + db_path, ADMIN_BOOTSTRAP_PASSWORD=pw)
            r = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertIn("GENERATED ADMIN PASSWORD", r.stdout, f"pw={pw!r}\n{r.stdout}\n{r.stderr}")
            self.assertIn("ADMIN admin False", r.stdout, f"pw={pw!r}")

    def test_good_configured_admin_password_is_used_and_not_printed(self):
        db_path = os.path.join(tempfile.mkdtemp(), "boot2.db")
        script = ("import os; os.environ['AROVA_SKIP_PRELOAD']='1'\n"
                  "from app import app\nfrom Database.models import Admin\n"
                  "with app.app_context():\n    print('OK', Admin.query.first().check_password('Str0ng-Chosen-Pass'))\n")
        env = dict(os.environ, DATABASE_URL="sqlite:///" + db_path, ADMIN_BOOTSTRAP_PASSWORD="Str0ng-Chosen-Pass")
        r = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertIn("OK True", r.stdout)
        self.assertNotIn("GENERATED", r.stdout)
        self.assertNotIn("Str0ng-Chosen-Pass", r.stdout.replace("OK True", ""))

    def test_manage_set_admin_password_rules(self):
        import manage
        os.environ["ADMIN_NEW_PASSWORD"] = "change-this-immediately"
        try:
            with self.assertRaises(SystemExit):
                manage.set_admin_password("mgr_test")
            os.environ["ADMIN_NEW_PASSWORD"] = "short"
            with self.assertRaises(SystemExit):
                manage.set_admin_password("mgr_test")
            os.environ["ADMIN_NEW_PASSWORD"] = "A-really-long-new-pass-1"
            manage.set_admin_password("mgr_test")
            with app.app_context():
                self.assertTrue(Admin.query.filter_by(username="mgr_test").first().check_password("A-really-long-new-pass-1"))
        finally:
            os.environ.pop("ADMIN_NEW_PASSWORD", None)


# =============================================================================
class FunctionalFixTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        app.config["CSRF_ENABLED"] = False
        with app.app_context():
            db.create_all()
            cls.parent = Parent(name="Two Kids", phone="9888800001")
            cls.teacher = Teacher(teacher_id="FT1", name="Func Teacher", phone="8200000001", approved=True)
            cls.teacher.set_password("secret123")
            db.session.add_all([cls.parent, cls.teacher]); db.session.commit()
            s1 = Student(name="Asha Kid", parent_phone="9888800001")
            s2 = Student(name="Bina Kid", parent_phone="9888800001")
            db.session.add_all([s1, s2]); db.session.commit()
            db.session.add(Attendance(student_id=s1.id, present_Lectures=8, total_Lectures=10)); db.session.commit()
            cls.parent_id, cls.teacher_id, cls.s1, cls.s2 = cls.parent.id, cls.teacher.id, s1.id, s2.id

    def setUp(self):
        rate_limit._events.clear()

    def _teacher(self):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(role="teacher", id=self.teacher_id, name="Func Teacher", phone="8200000001")
        return c

    def test_parent_sees_every_child_not_just_the_first(self):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(role="parent", id=self.parent_id, name="Two Kids", phone="9888800001", face_verified=True)
        html = c.get("/parent/dashboard").get_data(as_text=True)
        self.assertIn("Asha Kid", html); self.assertIn("Bina Kid", html)
        self.assertIn("80.0%", html)
        self.assertIn("No attendance record found yet", html)     # the child without a record

    def test_bad_attendance_input_is_a_message_not_a_crash(self):
        c = self._teacher()
        for data in ({}, {"student_id": "x", "present_Lectures": "1", "total_Lectures": "2"},
                     {"student_id": str(self.s2), "present_Lectures": "", "total_Lectures": "5"},
                     {"student_id": str(self.s2), "present_Lectures": "9", "total_Lectures": "5"},
                     {"student_id": str(self.s2), "present_Lectures": "-1", "total_Lectures": "5"},
                     {"student_id": "999999", "present_Lectures": "1", "total_Lectures": "5"}):
            r = c.post("/teacher/add-attendance", data=data)
            self.assertEqual(r.status_code, 302, data)
        with app.app_context():
            self.assertIsNone(Attendance.query.filter_by(student_id=self.s2).first())
            self.assertIsNone(Attendance.query.filter_by(student_id=999999).first())

    def test_valid_attendance_is_saved(self):
        c = self._teacher()
        r = c.post("/teacher/add-attendance", data={"student_id": str(self.s2), "present_Lectures": "4", "total_Lectures": "5"})
        self.assertEqual(r.status_code, 302)
        with app.app_context():
            rec = Attendance.query.filter_by(student_id=self.s2).first()
            self.assertEqual((rec.present_Lectures, rec.total_Lectures), (4, 5))

    def test_overlong_notice_is_refused(self):
        c = self._teacher()
        c.post("/teacher/notices", data={"message": "n" * 501})
        with app.app_context():
            self.assertEqual(Notice.query.filter(db.func.length(Notice.message) > 500).count(), 0)

    def test_teacher_registration_validates_phone_and_is_rate_limited(self):
        c = app.test_client()
        c.post("/teacher-register", data={"teacher_id": "BADP", "name": "n", "phone": "abc", "password": "secret123"})
        with app.app_context():
            self.assertIsNone(Teacher.query.filter_by(teacher_id="BADP").first())
        for i in range(6):
            c.post("/teacher-register", data={"teacher_id": f"SPAM{i}", "name": "n", "phone": f"83000000{i:02d}", "password": "secret123"})
        with app.app_context():
            self.assertEqual(Teacher.query.filter(Teacher.teacher_id.like("SPAM%")).count(), 5)

    def test_sms_bombing_many_numbers_from_one_address_is_stopped(self):
        c = app.test_client()
        for i in range(12):
            c.post("/register", data={"full_name": "Bomb", "phone": f"97000000{i:02d}"})
        with app.app_context():
            from services import otp_store
            issued = [k for k in otp_store._store if k[0] == "register" and k[1].startswith("97000000")]
        self.assertLessEqual(len(issued), 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
