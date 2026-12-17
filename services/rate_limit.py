"""Tiny in-memory sliding-window rate limiter.

Used to slow down brute-forcing (passwords, OTP guesses, face attempts) and
SMS spamming. State lives in this process's memory, which is correct for the
single gunicorn worker AROVA runs with (see Dockerfile / Procfile). If you
ever run multiple workers, move this (and services/otp_store.py and the
face-login state in services/face_login.py) to a shared store such as Redis.
"""

import time
import threading
from collections import defaultdict, deque

_events = defaultdict(deque)
_lock = threading.Lock()


def _purge(dq, window, now):
    while dq and now - dq[0] > window:
        dq.popleft()


def hit(key):
    """Record one event (e.g. a failed attempt) against `key`."""
    with _lock:
        _events[key].append(time.time())


def count(key, window):
    now = time.time()
    with _lock:
        dq = _events[key]
        _purge(dq, window, now)
        return len(dq)


def blocked(key, limit, window):
    """True if `key` has already recorded `limit` or more events in the last `window` seconds."""
    return count(key, window) >= limit


def retry_after(key, window):
    """Seconds until the oldest counted event leaves the window."""
    now = time.time()
    with _lock:
        dq = _events[key]
        _purge(dq, window, now)
        return int(max(1, window - (now - dq[0]))) if dq else 0


def reset(key):
    with _lock:
        _events.pop(key, None)
