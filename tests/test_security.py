"""Security regression tests (no camera / face photos needed).

Run from the project root:   python -m unittest tests.test_security -v
"""

import os
import sys
import base64
import json
import tempfile
import unittest

# Isolated database + settings, set BEFORE the app is imported.
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_tmp, "test.db")
os.environ["ADMIN_BOOTSTRAP_PASSWORD"] = "adminpass"
os.environ["DEMO_MODE"] = "false"          # so we can prove OTPs are NOT in the cookie
os.environ.pop("SECRET_KEY", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app, socketio                          # noqa: E402
from Database.models import db, Parent, Teacher, Chat, Admin  # noqa: E402
from services import otp_store, rate_limit             # noqa: E402

app.config["TESTING"] = True
app.config["CSRF_ENABLED"] = False        # CSRF has its own tests in tests/test_hardening.py


def _cookie_payload(client):
    """Decodes the (signed, NOT encrypted) session cookie so we can see what a user can read."""
    for c in client._cookies.values() if hasattr(client, "_cookies") else client.cookie_jar:
        if c.key == "session" if hasattr(c, "key") else c.name == "session":
            raw = (c.value if hasattr(c, "value") else c.value).split(".")[0]
            raw += "=" * (-len(raw) % 4)
            return base64.urlsafe_b64decode(raw.replace("-", "+").replace("_", "/")).decode(errors="ignore")
    return ""


def sign_in_parent(client, parent):
    with client.session_transaction() as s:
        s.update(role="parent", id=parent.id, name=parent.name, phone=parent.phone, face_verified=True)


def sign_in_teacher(client, teacher):
    with client.session_transaction() as s:
        s.update(role="teacher", id=teacher.id, name=teacher.name, phone=teacher.phone)


class SecurityTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with app.app_context():
            db.drop_all(); db.create_all()
            # Parent.id and Teacher.id are both 1: the collision the chat code must survive.
            cls.parent_a = Parent(name="Parent A", phone="9000000001")
            cls.parent_b = Parent(name="Parent B", phone="9000000002")
            cls.teacher = Teacher(teacher_id="T1", name="Teacher One", phone="8000000001", approved=True)
            cls.teacher.set_password("secret123")
            cls.pending = Teacher(teacher_id="T2", name="Pending", phone="8000000002", approved=False)
            cls.pending.set_password("secret123")
            admin = Admin(username="admin"); admin.set_password("adminpass")   # drop_all() removed the bootstrap one
            db.session.add_all([cls.parent_a, cls.parent_b, cls.teacher, cls.pending, admin])
            db.session.commit()
            cls.ids = dict(a=cls.parent_a.id, b=cls.parent_b.id, t=cls.teacher.id, pending=cls.pending.id)
            cls.a, cls.b, cls.t = cls.parent_a, cls.parent_b, cls.teacher

    def setUp(self):
        rate_limit._events.clear()

    # ---- the bypass ---------------------------------------------------------
    def test_protected_pages_redirect_to_signin_when_anonymous(self):
        c = app.test_client()
        expect = {
            "/parent/dashboard": "/login", "/chats": "/login", "/chat/1": "/login",
            "/teacher/dashboard": "/teacher-login", "/teacher/notices": "/teacher-login",
            "/teacher/add-student": "/teacher-login", "/teacher/add-attendance": "/teacher-login",
            "/teacher/attendance-report": "/teacher-login", "/teacher/attendance-analytics": "/teacher-login",
            "/teacher/chats": "/teacher-login", "/teacher/chat/1": "/teacher-login",
            "/admin/dashboard": "/admin/login",
        }
        for path, target in expect.items():
            r = c.get(path)
            self.assertEqual(r.status_code, 302, path)
            self.assertTrue(r.headers["Location"].endswith(target), f"{path} -> {r.headers['Location']}")

    def test_phone_number_alone_never_signs_a_parent_in(self):
        with app.app_context():
            from services import face_service
            import numpy as np
            os.makedirs(os.path.join(face_service.FACES_DIR, "9000000001"), exist_ok=True)
            np.save(os.path.join(face_service.FACES_DIR, "9000000001", "embeddings.npy"), np.ones((1, 512), "float32"))
        try:
            c = app.test_client()
            r = c.post("/login", data={"phone": "9000000001"})
            self.assertTrue(r.headers["Location"].endswith("/face-scan"))
            self.assertEqual(c.get("/parent/dashboard").status_code, 302)
            with c.session_transaction() as s:
                for key in ("role", "id", "face_verified"):
                    self.assertNotIn(key, s)
        finally:
            import shutil
            shutil.rmtree(os.path.join(face_service.FACES_DIR, "9000000001"), ignore_errors=True)

    def test_teacher_phone_number_is_not_a_login(self):
        c = app.test_client()
        r = c.post("/login", data={"phone": "8000000001"})
        self.assertTrue(r.headers["Location"].endswith("/teacher-login"))
        self.assertEqual(c.get("/teacher/dashboard").status_code, 302)

    def test_parent_cookie_without_face_flag_is_refused(self):
        c = app.test_client()
        with c.session_transaction() as s:
            s.update(role="parent", id=self.ids["a"], phone="9000000001")   # no face_verified
        self.assertEqual(c.get("/parent/dashboard").status_code, 302)

    def test_verified_parent_and_teacher_can_load_pages(self):
        with app.app_context():
            pa, t = db.session.get(Parent, self.ids["a"]), db.session.get(Teacher, self.ids["t"])
            c1, c2 = app.test_client(), app.test_client()
            sign_in_parent(c1, pa); sign_in_teacher(c2, t)
        for path in ("/parent/dashboard", "/chats", f"/chat/{self.ids['t']}"):
            self.assertEqual(c1.get(path).status_code, 200, path)
        for path in ("/teacher/dashboard", "/teacher/chats", f"/teacher/chat/{self.ids['a']}", "/teacher/attendance-report"):
            self.assertEqual(c2.get(path).status_code, 200, path)

    def test_parent_cannot_use_teacher_pages_and_vice_versa(self):
        with app.app_context():
            c1, c2 = app.test_client(), app.test_client()
            sign_in_parent(c1, db.session.get(Parent, self.ids["a"])); sign_in_teacher(c2, db.session.get(Teacher, self.ids["t"]))
        self.assertEqual(c1.get("/teacher/dashboard").status_code, 302)
        self.assertEqual(c2.get("/parent/dashboard").status_code, 302)

    def test_revoked_or_deleted_users_are_kicked_out_immediately(self):
        with app.app_context():
            tmp = Teacher(teacher_id="T9", name="Temp", phone="8000000009", approved=True); tmp.set_password("secret123")
            db.session.add(tmp); db.session.commit()
            c = app.test_client(); sign_in_teacher(c, tmp)
            self.assertEqual(c.get("/teacher/dashboard").status_code, 200)
            tmp.approved = False; db.session.commit()
            self.assertEqual(c.get("/teacher/dashboard").status_code, 302)
            db.session.delete(tmp); db.session.commit()

    def test_signed_in_pages_are_not_cached(self):
        with app.app_context():
            c = app.test_client(); sign_in_teacher(c, db.session.get(Teacher, self.ids["t"]))
        self.assertEqual(c.get("/teacher/dashboard").headers.get("Cache-Control"), "no-store")

    # ---- teacher / admin sign-in --------------------------------------------
    def test_teacher_login_rules(self):
        c = app.test_client()
        r1 = c.post("/teacher-login", data={"teacher_id": "NOPE", "password": "x"}, follow_redirects=True)
        r2 = c.post("/teacher-login", data={"teacher_id": "T1", "password": "wrong"}, follow_redirects=True)
        self.assertIn(b"Invalid ID or password", r1.data)
        self.assertIn(b"Invalid ID or password", r2.data)          # same message: no ID enumeration
        r3 = c.post("/teacher-login", data={"teacher_id": "T2", "password": "secret123"}, follow_redirects=True)
        self.assertIn(b"pending admin approval", r3.data)
        self.assertEqual(c.get("/teacher/dashboard").status_code, 302)
        r4 = c.post("/teacher-login", data={"teacher_id": "T1", "password": "secret123"})
        self.assertTrue(r4.headers["Location"].endswith("/teacher/dashboard"))
        self.assertEqual(c.get("/teacher/dashboard").status_code, 200)

    def test_teacher_login_is_rate_limited(self):
        c = app.test_client()
        for _ in range(8):
            c.post("/teacher-login", data={"teacher_id": "T1", "password": "wrong"})
        r = c.post("/teacher-login", data={"teacher_id": "T1", "password": "secret123"}, follow_redirects=True)
        self.assertIn(b"Too many failed attempts", r.data)

    def test_admin_login_and_guard(self):
        c = app.test_client()
        self.assertEqual(c.get("/admin/login").status_code, 200)     # sign-in page itself must load (no redirect loop)
        c.post("/admin/login", data={"username": "admin", "password": "wrong"})
        self.assertEqual(c.get("/admin/dashboard").status_code, 302)
        c.post("/admin/login", data={"username": "admin", "password": "adminpass"})
        self.assertEqual(c.get("/admin/dashboard").status_code, 200)

    # ---- OTP -----------------------------------------------------------------
    def test_registration_cannot_skip_otp(self):
        c = app.test_client()
        c.post("/register", data={"full_name": "New Parent", "phone": "9111111111"})
        self.assertEqual(c.get("/register-face").status_code, 302)
        self.assertEqual(c.post("/save-face-sample", json={"image": "data:,"}).status_code, 400)
        self.assertEqual(c.post("/finish-face-registration").status_code, 400)

    def test_otp_is_not_readable_from_the_cookie(self):
        c = app.test_client()
        c.post("/register", data={"full_name": "Cookie Check", "phone": "9222222222"})
        code = otp_store._store[("register", "9222222222")]["code"]
        self.assertNotIn(code, _cookie_payload(c))

    def test_otp_single_use_expiry_and_attempt_limit(self):
        code = otp_store.issue("t", "s")
        self.assertFalse(otp_store.verify("t", "s", "000000"))
        self.assertTrue(otp_store.verify("t", "s", code))
        self.assertFalse(otp_store.verify("t", "s", code))                 # single use
        code = otp_store.issue("t", "s2")
        for _ in range(5):
            otp_store.verify("t", "s2", "000000")
        self.assertFalse(otp_store.verify("t", "s2", code))                # locked after 5 wrong guesses

    def test_otp_send_is_rate_limited(self):
        c = app.test_client()
        for _ in range(4):
            r = c.post("/register", data={"full_name": "Spam", "phone": "9333333333"}, follow_redirects=True)
        self.assertIn(b"Too many codes requested", r.data)

    # ---- sockets ---------------------------------------------------------------
    def _sock(self, client):
        return socketio.test_client(app, flask_test_client=client)

    def test_socket_rejects_anonymous(self):
        self.assertFalse(self._sock(app.test_client()).is_connected())

    def test_chat_is_private_authenticated_and_role_qualified(self):
        with app.app_context():
            pa, pb, t = (db.session.get(Parent, self.ids["a"]), db.session.get(Parent, self.ids["b"]), db.session.get(Teacher, self.ids["t"]))
            ca, cb, ct = app.test_client(), app.test_client(), app.test_client()
            sign_in_parent(ca, pa); sign_in_parent(cb, pb); sign_in_teacher(ct, t)
        sa, sb, st = self._sock(ca), self._sock(cb), self._sock(ct)
        self.assertTrue(sa.is_connected() and sb.is_connected() and st.is_connected())

        sa.emit("join_room", {"peer_id": self.ids["t"]})
        st.emit("join_room", {"peer_id": self.ids["a"]})
        sb.emit("join_room", {"peer_id": self.ids["t"]})          # parent B's own room with the teacher
        for s in (sa, sb, st): s.get_received()

        # Parent A sends, trying to forge the sender identity
        sa.emit("send_message", {"peer_id": self.ids["t"], "sender_id": 999, "sender_role": "teacher",
                                 "message": "<img src=x onerror=alert(1)> hello"})
        got_t = [m for m in st.get_received() if m["name"] == "receive_message"]
        got_b = [m for m in sb.get_received() if m["name"] == "receive_message"]
        self.assertEqual(len(got_t), 1)
        self.assertEqual(got_t[0]["args"][0]["sender_id"], self.ids["a"])       # forged id ignored
        self.assertEqual(got_t[0]["args"][0]["sender_role"], "parent")          # forged role ignored
        self.assertEqual(got_b, [])                                             # parent B sees nothing

        with app.app_context():
            row = Chat.query.order_by(Chat.id.desc()).first()
            self.assertEqual((row.sender_id, row.sender_role, row.receiver_id, row.receiver_role),
                             (self.ids["a"], "parent", self.ids["t"], "teacher"))

        # oversize message is truncated, empty ignored, unknown peer ignored
        sa.emit("send_message", {"peer_id": self.ids["t"], "message": "x" * 5000})
        sa.emit("send_message", {"peer_id": self.ids["t"], "message": "   "})
        sa.emit("send_message", {"peer_id": 424242, "message": "ghost"})
        msgs = [m["args"][0]["message"] for m in st.get_received() if m["name"] == "receive_message"]
        self.assertEqual([len(m) for m in msgs], [1000])

        # read receipts only go to the right room
        st.emit("message_seen", {"peer_id": self.ids["a"]})
        seen_a = [m for m in sa.get_received() if m["name"] == "seen_update"]
        seen_b = [m for m in sb.get_received() if m["name"] == "seen_update"]
        self.assertEqual(len(seen_a), 1); self.assertEqual(seen_b, [])

    def test_chat_pages_do_not_inject_html(self):
        with app.app_context():
            c = app.test_client(); sign_in_parent(c, db.session.get(Parent, self.ids["a"]))
        html = c.get(f"/chat/{self.ids['t']}").get_data(as_text=True)
        self.assertNotIn("innerHTML", html)
        self.assertIn("createTextNode", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
