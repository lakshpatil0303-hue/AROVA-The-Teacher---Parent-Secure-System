"""Minimal CSRF protection (no extra dependency).

A random token lives in the signed session. Every POST/PUT/PATCH/DELETE must
send it back, either as a hidden form field named ``csrf_token`` or in an
``X-CSRF-Token`` header (used by the camera pages' fetch() calls). A page on
another website can make the browser *send* the session cookie, but it can't
read the token, so forged requests are rejected.

Templates use ``{{ csrf_token() }}``.
"""

import hmac
import secrets

from flask import session, request, jsonify, make_response

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
FIELD = "csrf_token"
HEADER = "X-CSRF-Token"
# Endpoints called with fetch() by the camera pages: they must always get JSON back,
# even when the token is missing/expired, or the page can't show a useful message.
JSON_PATHS = {"/face-scan/new", "/verify-face", "/save-face-sample", "/finish-face-registration"}
_MSG = "Your session expired or the request was not valid. Please reload the page and try again."


def token():
    t = session.get("_csrf")
    if not t:
        t = secrets.token_urlsafe(32)
        session["_csrf"] = t
    return t


def _check():
    from flask import current_app
    if not current_app.config.get("CSRF_ENABLED", True):
        return None
    if request.method in SAFE_METHODS:
        return None

    expected = session.get("_csrf") or ""
    sent = request.form.get(FIELD) or request.headers.get(HEADER) or ""
    if expected and sent and hmac.compare_digest(str(sent), str(expected)):
        return None

    wants_json = (request.path in JSON_PATHS or request.is_json or request.headers.get(HEADER) is not None
                  or "application/json" in (request.headers.get("Accept") or ""))
    if wants_json:
        # Superset of the keys the camera pages look at, so they show a clear message.
        resp = jsonify({"ok": False, "saved": False, "success": False, "status": "expired",
                        "message": _MSG, "error": _MSG})
        resp.status_code = 400
        return resp
    return make_response(
        f"<h3>Request rejected</h3><p>{_MSG}</p><p><a href='/'>Back to the home page</a></p>", 400)


def init_app(app):
    app.jinja_env.globals["csrf_token"] = token
    app.before_request(_check)
