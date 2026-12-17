"""Login guards.

Every protected page is wrapped in one of these. If the visitor is not fully
signed in, they are sent to the matching sign-in page instead of the page they
asked for. The guards re-check the database on every request, so deleting a
parent/teacher or revoking a teacher's approval takes effect immediately.

A parent counts as signed in ONLY after the face check has passed - that is the
`face_verified` flag, which is set in exactly one place (the /verify-face
success path). Typing a phone number alone never grants access.
"""

from functools import wraps

from flask import session, redirect, url_for, flash, g

from Database.models import db, Parent, Teacher, Admin


def _to_login(endpoint, message="Please sign in to continue"):
    flash(message, "error")
    return redirect(url_for(endpoint))


def parent_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "parent" or not session.get("face_verified") or not session.get("id"):
            return _to_login("auth.login")

        parent = db.session.get(Parent, session["id"])
        if parent is None or parent.phone != session.get("phone"):
            session.clear()
            return _to_login("auth.login", "Your session is no longer valid. Please sign in again.")

        g.user = parent
        return view(*args, **kwargs)
    return wrapped


def teacher_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "teacher" or not session.get("id"):
            return _to_login("auth.teacher_login")

        teacher = db.session.get(Teacher, session["id"])
        if teacher is None or not teacher.approved:
            session.clear()
            return _to_login("auth.teacher_login", "Your session is no longer valid. Please sign in again.")

        g.user = teacher
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin" or not session.get("id"):
            return _to_login("admin.admin_login")

        admin = db.session.get(Admin, session["id"])
        if admin is None:
            session.clear()
            return _to_login("admin.admin_login", "Your session is no longer valid. Please sign in again.")

        g.user = admin
        return view(*args, **kwargs)
    return wrapped
