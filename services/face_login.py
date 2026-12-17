"""Face login: identity check + random head-turn liveness challenge.

Flow (all decided on the SERVER - the browser only shows instructions):

  1. center   Look straight at the camera. The face must be recognised as the
              registered parent for a few consecutive frames.
  2. turn     The server picks LEFT or RIGHT at random *now* and tells the
              browser. The person must turn their head that way while the same
              face stays in view.
  3. return   Look straight again; the face must be recognised once more.

Why this defeats the easy attacks:
  * A photo (printed or on a phone) matches identity in step 1, but it cannot
    turn its head in a direction that was chosen randomly moments earlier.
    (Tilting a flat photo doesn't work either - see Face.yaw_offset.)
  * Turning is measured from the neural network's facial landmarks, not from
    an eye-open/closed guess, so it doesn't depend on lighting or glasses the
    way the old blink detector did.

Honest limits: this is *active* liveness. It stops photos and pre-recorded
clips of the wrong movement, but a determined attacker holding a live video
of the parent, or several photos at different angles swapped in quickly,
could still get through. Adding a passive anti-spoofing network is the next
step up if the stakes ever justify it.

State is kept in server memory (single-worker; see services/rate_limit.py).
"""

import time
import secrets
import threading

from services import face_service as fs
from services import rate_limit

# --- timings / counts --------------------------------------------------------
TOTAL_TIMEOUT = 75          # whole attempt
TURN_TIMEOUT = 25           # from being told the direction
RETURN_TIMEOUT = 20         # from finishing the turn
CENTER_FRAMES = 3           # consecutive good frontal matches to start
TURN_FRAMES = 2             # consecutive turned frames
RETURN_FRAMES = 2           # consecutive good frontal matches to finish
MAX_MISMATCH_FRAMES = 12    # clear-but-wrong-face frames before the attempt fails
MAX_SPOOF_FRAMES = 10       # frames judged "photo/screen" before the attempt fails
LIVE_WINDOW = 3             # liveness is averaged over this many recent frames
STATE_TTL = 600

# --- lock-out ----------------------------------------------------------------
# Failures are counted per (phone number, client IP), so a stranger who knows a
# parent's number can only lock out THEIR OWN address, not the real parent.
# A much higher per-phone ceiling still stops a slow guessing attack spread
# over many addresses.
MAX_FAILED_ATTEMPTS = 6
LOCK_WINDOW = 600           # seconds
GLOBAL_MAX_FAILED = 40
GLOBAL_WINDOW = 3600

_states = {}
_lock = threading.Lock()


def lock_key(phone, ip=""):
    return f"face:{phone}:{ip}"


def global_key(phone):
    return f"faceall:{phone}"


def is_locked(phone, ip=""):
    return (rate_limit.blocked(lock_key(phone, ip), MAX_FAILED_ATTEMPTS, LOCK_WINDOW)
            or rate_limit.blocked(global_key(phone), GLOBAL_MAX_FAILED, GLOBAL_WINDOW))


def lock_minutes(phone, ip=""):
    secs = 0
    if rate_limit.blocked(lock_key(phone, ip), MAX_FAILED_ATTEMPTS, LOCK_WINDOW):
        secs = max(secs, rate_limit.retry_after(lock_key(phone, ip), LOCK_WINDOW))
    if rate_limit.blocked(global_key(phone), GLOBAL_MAX_FAILED, GLOBAL_WINDOW):
        secs = max(secs, rate_limit.retry_after(global_key(phone), GLOBAL_WINDOW))
    return max(1, secs // 60 + 1)


def start(phone, ip=""):
    """Begins a fresh attempt; returns the token to keep in the session."""
    token = secrets.token_urlsafe(18)
    now = time.time()
    with _lock:
        for k in [k for k, v in _states.items() if now - v["created"] > STATE_TTL]:
            _states.pop(k, None)
        _states[token] = {
            "phone": phone,
            "ip": ip,
            "suspicious": False,    # saw a wrong face or a photo/screen at some point
            "created": now,
            "phase": "center",
            "direction": None,
            "streak": 0,
            "mismatch": 0,
            "spoof": 0,
            "live_hist": [],
            "phase_started": now,
            "enrolled": fs.load_enrollment(phone),
        }
    return token


def discard(token):
    with _lock:
        _states.pop(token, None)


def _resp(status, phase, message, progress, direction=None, pose=None, extra=None):
    out = {
        "status": status,           # continue | success | failed | expired
        "phase": phase,             # center | turn | return
        "message": message,
        "progress": progress,       # 0..100
        "direction": direction,     # "left" | "right" | None
        "pose": None if pose is None else round(pose, 3),
        "turn_target": fs.TURN_MIN,
    }
    if extra:
        out.update(extra)
    return out


def _fail(state, token, message, counted=True):
    """Ends the attempt. `counted` decides whether it counts toward the lock-out.
    An attempt that merely timed out without ever showing a face is NOT counted:
    otherwise anyone could lock a parent out by opening attempts and idling."""
    if counted:
        rate_limit.hit(lock_key(state["phone"], state["ip"]))
        rate_limit.hit(global_key(state["phone"]))
    discard(token)
    return _resp("failed", state["phase"], message, 0)


def step(token, phone, frame):
    """Feeds one webcam frame into the attempt and returns what to tell the browser."""

    now = time.time()
    with _lock:
        state = _states.get(token)

    if state is None or state["phone"] != phone:
        return _resp("expired", "center", "This attempt expired — please start again.", 0)

    ip = state["ip"]
    if is_locked(phone, ip):
        discard(token)
        return _resp("failed", state["phase"],
                     f"Too many failed attempts. Try again in about {lock_minutes(phone, ip)} minute(s).", 0,
                     extra={"locked": True})

    enrolled = state["enrolled"]
    if enrolled is None:
        discard(token)
        return _resp("failed", "center",
                     "No face data found for this account. Ask an admin to remove the account, then register again.", 0,
                     extra={"no_enrollment": True})

    if now - state["created"] > TOTAL_TIMEOUT:
        # Count it only if there was something suspicious, or the identity check
        # had already passed (a photo that matched but couldn't turn its head).
        return _fail(state, token, "Took too long — please try again.",
                     counted=state["suspicious"] or state["phase"] != "center")

    phase = state["phase"]
    direction = state["direction"]
    base_progress = {"center": 0, "turn": 34, "return": 67}[phase]

    # ---- look at the frame ---------------------------------------------------
    faces = fs.detect_faces(frame)
    face = fs.largest_face(faces)

    if face is None:
        state["streak"] = 0
        msg = "Keep your face in view while turning" if phase == "turn" else "No face detected — face the camera in good light"
        _log(phone, phase, "no_face", None, None, None)
        return _resp("continue", phase, msg, base_progress, direction)

    if fs.has_multiple_people(faces, face):
        state["streak"] = 0
        _log(phone, phase, "multiple_faces", None, face.yaw_offset, None)
        return _resp("continue", phase, "Only one person should be in view", base_progress, direction, face.yaw_offset)

    off = face.yaw_offset
    too_small = face.width < fs.LOGIN_MIN_FACE_WIDTH_RATIO * frame.shape[1]
    if too_small or not fs.kps_inside(face, frame.shape):
        state["streak"] = 0
        _log(phone, phase, "too_small_or_cut_off", None, off, face.width)
        return _resp("continue", phase, "Move a little closer and keep your whole face in view",
                     base_progress, direction, off)

    # ---- passive liveness: is this a live face, or a photo / screen? ---------
    # Judged on the AVERAGE of the last LIVE_WINDOW frames so one noisy frame
    # can't reject a real person (or let a photo squeak through).
    paper_p, real_p, screen_p = (float(v) for v in fs.liveness_scores(frame, face))
    hist = state["live_hist"]
    hist.append(real_p)
    del hist[:-LIVE_WINDOW]
    live_avg = sum(hist) / len(hist)

    if fs.LIVENESS_ENABLED and live_avg < fs.LIVENESS_MIN:
        state["streak"] = 0
        state["spoof"] += 1
        state["suspicious"] = True
        kind = "a screen" if screen_p > paper_p else "a printed photo"
        _log(phone, phase, f"SPOOF? real={real_p:.2f} paper={paper_p:.2f} screen={screen_p:.2f} ({state['spoof']}/{MAX_SPOOF_FRAMES})",
             None, off, face.width, live_avg)
        if state["spoof"] >= MAX_SPOOF_FRAMES:
            return _fail(state, token, "This looks like a photo or a screen, not a live face. Please use your real face, in good light.")
        return _resp("continue", phase, f"Live face not detected — this looks like {kind}. Use your real face.",
                     base_progress, direction, off)

    log = lambda what, score, off_, width: _log(phone, phase, what, score, off_, width, live_avg)

    emb, sharp = fs.embed_face(frame, face)
    if emb is None:
        return _resp("continue", phase, "Couldn't read your face — try again", base_progress, direction, off)
    score = fs.match_score(emb, enrolled)
    frontal = abs(off) <= fs.FRONTAL_MAX

    # ---- phase logic ---------------------------------------------------------
    if phase == "center":
        if not frontal:
            state["streak"] = 0
            log("not_frontal", score, off, face.width)
            return _resp("continue", phase, "Look straight at the camera", 0, None, off)

        if score < fs.MATCH_THRESHOLD:
            state["streak"] = 0
            state["mismatch"] += 1
            state["suspicious"] = True
            log("no_match", score, off, face.width)
            if state["mismatch"] >= MAX_MISMATCH_FRAMES:
                return _fail(state, token, "Face not recognised. Check the lighting and that you're the registered parent, then try again.")
            return _resp("continue", phase, "Face not recognised — adjust your position or lighting", 0, None, off)

        state["streak"] += 1
        log(f"match {state['streak']}/{CENTER_FRAMES}", score, off, face.width)
        if state["streak"] >= CENTER_FRAMES:
            state.update(phase="turn", streak=0, mismatch=0, phase_started=now,
                         direction=secrets.choice(("left", "right")))
            return _resp("continue", "turn", f"Recognised. Now slowly turn your head to your {state['direction'].upper()}",
                         34, state["direction"], off)
        return _resp("continue", phase, "Recognised — hold still…", int(34 * state["streak"] / CENTER_FRAMES), None, off)

    if phase == "turn":
        if now - state["phase_started"] > TURN_TIMEOUT:
            return _fail(state, token, "You didn't turn your head in time — please try again.")

        want = fs.TURN_MIN if direction == "left" else -fs.TURN_MIN
        turned_right_way = off >= want if direction == "left" else off <= want
        turned_wrong_way = off <= -fs.TURN_MIN if direction == "left" else off >= fs.TURN_MIN

        if turned_wrong_way:
            state["streak"] = 0
            log("wrong_way", score, off, face.width)
            return _resp("continue", phase, f"Other way — turn to your {direction.upper()}", 34, direction, off)

        if not turned_right_way:
            state["streak"] = 0
            log("not_turned_enough", score, off, face.width)
            return _resp("continue", phase, f"Turn your head further to your {direction.upper()}", 34, direction, off)

        if score < fs.TURN_MATCH_MIN:
            state["streak"] = 0
            state["mismatch"] += 1
            state["suspicious"] = True
            log("turn_no_match", score, off, face.width)
            if state["mismatch"] >= MAX_MISMATCH_FRAMES:
                return _fail(state, token, "Face not recognised while turning — please try again.")
            return _resp("continue", phase, "Face not recognised — keep the same person in view", 34, direction, off)

        state["streak"] += 1
        log(f"turned {state['streak']}/{TURN_FRAMES}", score, off, face.width)
        if state["streak"] >= TURN_FRAMES:
            state.update(phase="return", streak=0, mismatch=0, phase_started=now)
            return _resp("continue", "return", "Good. Now look straight at the camera again", 67, None, off)
        return _resp("continue", phase, "Hold it there…", 50, direction, off)

    # phase == "return"
    if now - state["phase_started"] > RETURN_TIMEOUT:
        return _fail(state, token, "Took too long to look back — please try again.")

    if not frontal:
        state["streak"] = 0
        log("not_frontal", score, off, face.width)
        return _resp("continue", phase, "Look straight at the camera", 67, None, off)

    if score < fs.MATCH_THRESHOLD:
        state["streak"] = 0
        state["mismatch"] += 1
        state["suspicious"] = True
        log("no_match", score, off, face.width)
        if state["mismatch"] >= MAX_MISMATCH_FRAMES:
            return _fail(state, token, "Face not recognised — please try again.")
        return _resp("continue", phase, "Face not recognised — adjust your position or lighting", 67, None, off)

    state["streak"] += 1
    log(f"match {state['streak']}/{RETURN_FRAMES}", score, off, face.width)
    if state["streak"] >= RETURN_FRAMES:
        rate_limit.reset(lock_key(phone, ip))
        rate_limit.reset(global_key(phone))
        discard(token)
        return _resp("success", "return", "Verified", 100, None, off)
    return _resp("continue", phase, "Verifying…", 85, None, off)


def _log(phone, phase, what, score, off, width, real=None):
    sc = "n/a" if score is None else f"{score:.2f}"
    o = "n/a" if off is None else f"{off:+.2f}"
    w = "n/a" if width is None else f"{width:.0f}px"
    r = "" if real is None else f" live={real:.2f} (need {fs.LIVENESS_MIN})"
    print(f"[verify] phone={phone} phase={phase} {what} score={sc} (need {fs.MATCH_THRESHOLD}) yaw={o} face_width={w}{r}", flush=True)
