"""Server-side one-time-password store.

Previously OTPs were kept in Flask's session cookie. That cookie is signed but
NOT encrypted, so the person requesting the OTP could simply base64-decode
their own cookie and read it - the "verification" proved nothing about who
owns the phone. Now the code lives only in server memory, expires, is
single-use, and locks after too many wrong guesses.

Single-process memory (see services/rate_limit.py for the multi-worker note).
"""

import hmac
import time
import secrets
import threading

OTP_TTL_SECONDS = 300
MAX_VERIFY_ATTEMPTS = 5

_store = {}          # (purpose, subject) -> {"code", "exp", "attempts"}
_lock = threading.Lock()


def _purge(now):
    for k in [k for k, v in _store.items() if v["exp"] < now]:
        _store.pop(k, None)


def issue(purpose, subject, ttl=OTP_TTL_SECONDS):
    """Creates (replacing any previous) a 6-digit code for (purpose, subject)."""
    code = str(secrets.randbelow(900000) + 100000)
    now = time.time()
    with _lock:
        _purge(now)
        _store[(purpose, subject)] = {"code": code, "exp": now + ttl, "attempts": 0}
    return code


def verify(purpose, subject, submitted):
    """True only for the right, unexpired code; consumes it on success."""
    submitted = (submitted or "").strip()
    now = time.time()
    with _lock:
        _purge(now)
        rec = _store.get((purpose, subject))
        if not rec:
            return False
        rec["attempts"] += 1
        if rec["attempts"] > MAX_VERIFY_ATTEMPTS:
            _store.pop((purpose, subject), None)
            return False
        if hmac.compare_digest(rec["code"], submitted):
            _store.pop((purpose, subject), None)
            return True
        return False


def discard(purpose, subject):
    with _lock:
        _store.pop((purpose, subject), None)
