# Changelog

## Hardening pass (latest)

Security
* **DEMO_MODE now defaults to off** (code, `secrets.env`, example). With it on, OTPs were shown on the page, so anyone could register a phone number they don't own or reset a teacher's password.
* **No more published admin password.** A blank/placeholder `ADMIN_BOOTSTRAP_PASSWORD` is never used; a strong one is generated and logged once. New `manage.py set-admin-password`. Startup warns if an existing admin still has a placeholder password.
* **CSRF protection on every POST** (`services/csrf.py`); camera pages send an `X-CSRF-Token` header and always get JSON errors back.
* **Admin approve / reject / reset / delete and notice delete are POST-only** (they were GET links that a malicious page could trigger).
* **Face lock-out can't be used to lock out someone else.** Failures count per phone + IP; an attempt that never shows a face doesn't count; a high per-phone ceiling remains against distributed guessing.
* **Oversized-image guard** (`services/imaging.py`): a 3 MB JPEG could allocate ~1.8 GB of RAM. Header is checked first; also `OPENCV_IO_MAX_IMAGE_PIXELS`.
* **Liveness is now also checked at face enrolment**, so a photo can't be stored as someone's face.
* Per-address ceilings on OTP texts and teacher registrations; teacher phone numbers validated; notice length capped.
* Security headers (CSP, X-Frame-Options, nosniff, Referrer-Policy, Permissions-Policy). socket.io and Chart.js are served locally (pinned, no CDN).
* Optional `TRUST_PROXY` (ProxyFix) so per-IP limits work behind a reverse proxy.

Reliability
* `DATABASE_URL` relative path inside Docker is redirected to `/app/data/arova.db`; startup warns if `/app/data` or `/app/faces` are not mounted volumes. `Dockerfile` creates both folders.
* `.dockerignore` also excludes `data/`, `*.db`, `instance/`. (`config/secrets.env` was already excluded.)
* Config parsing tolerates trailing `# comments` (docker `--env-file` keeps them).

Fixes
* A parent with several children now sees every child's attendance.
* Attendance form validates input (was a 500 on bad input; accepted unknown students and present > total).
* Attendance chart no longer breaks on student names containing quotes.

Tests: 62 pass (25 existing + 37 new in `tests/test_hardening.py`).

---

# Earlier changelog — AROVA fix + redesign pass

## Backend bug fixes

1. **Case-mismatch imports** — `from database.models import ...` → `from Database.models import ...`
   in `app.py`, `routes/auth_routes.py`, `routes/parent_routes.py`, `routes/teacher_routes.py`.
   (Worked by luck on Windows only; broke on case-sensitive filesystems.)
2. **Missing dependencies** — `Flask-SQLAlchemy` and `Flask-SocketIO` were used but never listed
   in `requirement.txt`. Added, along with `python-socketio`, `python-engineio`, `python-dotenv`.
3. **`opencv-python` → `opencv-contrib-python`** — face matching's `cv2.face` module requires the
   contrib build; the plain build doesn't have it.
4. **Unpinned/nonexistent package versions** — `requirement.txt` had numpy/opencv/pillow versions
   that don't exist as real releases. Repinned to known-good, mutually compatible versions.
5. **Hardcoded secret key** in `app.py` → now loaded from `config/secrets.env` via `config/config.py`.
6. **Hardcoded Tesseract path** (`C:\Tesseract\tesseract.exe`, your machine only) → now loaded from
   `config/secrets.env` (`TESSERACT_CMD`).
7. **Plaintext teacher passwords** — stored and compared with `==`. Now hashed with
   `werkzeug.security.generate_password_hash` / `check_password_hash`.
8. **Broken redirect** — teacher login via `/login` redirected to `/teacher-dashboard` (no such
   route) instead of `/teacher/dashboard`.
9. **Route collision** — `auth_routes.py`'s `dashboard()` and `parent_routes.py`'s
   `parent_dashboard()` both registered `/parent/dashboard`. Removed the dead duplicate in
   `auth_routes.py`; `parent.parent_dashboard` is now the only route.
10. **Template filename mismatches** (case-sensitive, broke on non-Windows hosting):
    - `otp.html` → `OTP.html`
    - `parents_chat_list.html` → `parent_chat_list.html`
11. **Missing template** — `teacher_chat_list.html` was referenced but didn't exist. Created it.
12. **Wrong session key** — `teacher_chat_list()` read `session["teacher_id"]`, which is never set
    (login sets `session["id"]`). Fixed to `session.get("id")`.
13. **Wrong DB query fields** — same function filtered `Chat` by `sender_phone`/`receiver_phone`,
    fields that don't exist on the model (it has `sender_id`/`receiver_id`). Fixed.
14. **Wrong `url_for` kwarg** — `parent_chat_list.html` called
    `url_for('parent.parent_chat', id=chat.teacher_id)` but the route expects `teacher_id=...`.
    Would have raised a `BuildError`. Fixed.
15. **Field mismatch** — `parent_dashboard.html` referenced `attendance.total_days` /
    `present_days`; the `Attendance` model actually has `total_Lectures` / `present_Lectures`.
    Fixed, and guarded the percentage calculation against divide-by-zero.
16. **`debug=True`** hardcoded for the run call → now reads `FLASK_DEBUG` env var (defaults true
    for local dev, set to `false` for anything resembling production).
17. Removed the unreachable/dead `dashboard.html` template (superseded by `parent_dashboard.html`).
18. **`socket_chat.py` was dead code, unused and buggy** (`from database.models import Chat, db, data, msg`
    — `data`/`msg` aren't real importable names). Rewrote it properly and moved all Socket.IO event
    handling into it (`join_room`, `send_message`, `message_seen`), then wired it into `app.py` via
    `register_socket_events(socketio)`, removing the duplicate inline handler that used to live in
    `app.py`. Chat sending/receiving/seen-receipts all go through one consolidated, correct path now.
19. **"Seen" receipts never actually fired** — `mark_seen()` looked up `Chat.query.get(chat_phone)`,
    which queries by primary key, not phone, so it could never match. Rewrote to mark all unseen
    messages between the two users as seen, and wired `socket.emit("message_seen", ...)` into
    `parent_chat.html` / `teacher_chat.html` on page load, so unread badges in the chat lists now
    clear correctly when a thread is opened.

## Security / repo hygiene

- Added `.gitignore`: excludes `venv/`, `config/secrets.env`, the SQLite DB, registered face
  images, and uploaded ID photos.
- Removed a real Aadhaar card image and a personal WhatsApp photo that were sitting in
  `uploads/temp_ids/` from this delivered copy — **do not commit personal ID images to git,
  public or private.** If they were already pushed, they're still in git history even after
  deletion; see README "Security notes" for cleanup steps.
- Added `config/secrets.env.example` (placeholder values, safe to commit) so `config/secrets.env`
  itself can stay gitignored.

## New features (second pass)

20. **Real, trained face recognition** — `services/face_service.py` now trains an LBPH model on
    multiple samples per person (8 by default, up from the original 1), caches the trained model
    in memory and on disk (`Database/face_model.yml` + `face_labels.json`), and only retrains on
    registration instead of on every single video frame during login (previously: full retrain
    from scratch on every ~300ms poll during a login attempt).
21. **Registration face capture moved to the browser.** This was a critical bug, not just a nice-to-have:
    the old registration flow called `capture_face()`, which opened `cv2.VideoCapture(0)` — the
    *server's own webcam* — with a `cv2.imshow()` GUI window. That only worked because your dev
    machine happened to have a camera attached to whatever process ran `python app.py`; it would
    crash immediately on any real deployment (no camera, no display on a server). New flow:
    `face_register.html` captures samples via the browser's `getUserMedia`, same as login already
    did, POSTing each frame to `/save-face-sample`.
22. **Fixed a concurrency bug in registration** — pending OTP/name/phone were stored in a
    module-level global dict (`pending_parent = {}`), shared across *every* concurrent user. Two
    people registering at the same time would silently overwrite each other's pending data. Moved
    to per-request Flask `session` state instead.
23. **Real SMS delivery** — `services/sms_service.py` sends OTPs via Twilio when
    `TWILIO_SID`/`TWILIO_AUTH_TOKEN`/`TWILIO_FROM_NUMBER` are configured, and falls back to
    console logging when they aren't (so local dev still works without a Twilio account).
24. **Admin role** — new `Admin` model, `/admin/login`, and an admin dashboard. New teacher
    registrations are created with `approved=False` and can't log in until an admin approves them
    from the dashboard (or rejects/deletes the pending registration). First admin account is
    auto-created on startup from `ADMIN_BOOTSTRAP_USERNAME`/`ADMIN_BOOTSTRAP_PASSWORD`.
25. **Deployment readiness** — added `Dockerfile` (installs Tesseract + graphics libs at the OS
    level, since pip alone can't), `Procfile` (gunicorn + eventlet for production, rather than the
    Flask dev server), switched to `opencv-contrib-python-headless` (servers have no display), and
    moved the old desktop-webcam scripts into `local_dev_tools/` with a README explaining they
    aren't used by the deployed app and won't run on a server. See README's "Deployment" section
    for what still needs your own setup (persistent storage / HTTPS / a message queue if you scale
    past one worker).

## Third pass — liveness detection, demo mode, and a chat bug

26. **Blink-based liveness detection** — `services/face_service.py` now runs OpenCV's built-in
    eye cascade alongside face detection. Login requires an observed open → closed → open eye
    cycle (tracked across the request sequence via `BlinkTracker`, stored in the session) *in
    addition to* a face match. Stops the simplest spoofing attack — holding up a printed or
    gallery photo, which has no eye-state changes — though it's a lightweight check, not
    unbeatable (a video replay could still pass). Face-scan UI now instructs the user to blink
    and gives a specific hint ("Please blink naturally" vs "Face not recognized") instead of one
    generic message.
27. **Demo Mode for OTP** — new `DEMO_MODE` config flag (on by default). When enabled, the OTP is
    shown directly on the verification page, not just logged server-side, so anyone testing a
    deployed instance can get through registration without needing terminal/log access. Intended
    for demos/coursework, not real deployments with real user data — turn it off
    (`DEMO_MODE=false`) once real Twilio SMS is configured for actual users.
28. **Parent chat was silently broken** — `session["id"]` was set for teachers at login but never
    for parents, even though `parent_chat.html` and `parent_routes.py` both depend on
    `session['id']` for `sender_id` / chat queries. Now set once face verification succeeds.
29. Clearer camera error messages — "no camera found" vs "permission denied" vs a generic error
    were all previously reported as the same "Camera permission denied" message, which was
    actively misleading for the "my PC has no webcam" case.
## Fourth pass — critical chat privacy bug, dashboard data wiring, Aadhaar removal

30. **Critical: chat messages were broadcast to every connected client, not just the intended
    pair.** `socket_chat.py` used `emit(..., broadcast=True)` for `send_message` and `seen_update`,
    and defined a `join_room` handler that nothing ever actually called. With multiple parents and
    teachers online, every message anyone sent landed in every open chat window across the whole
    site, regardless of who it was addressed to. Rewrote to use real Socket.IO rooms: each
    parent<->teacher pair gets a deterministic room name, both `parent_chat.html` and
    `teacher_chat.html` now actually join it on page load, and all message/seen events are scoped
    to `room=...` instead of broadcasting globally.
31. **`parent_dashboard()` never queried notices or attendance at all** — only teachers were passed
    to the template, so the Attendance and Notices cards on a parent's dashboard always showed
    empty regardless of what a teacher had actually posted (teacher-side pages queried correctly;
    the parent route just never wired the same data in). Fixed: now queries `Notice`, finds the
    linked `Student` by `parent_phone`, and pulls their `Attendance` record.
32. **Unread message badges added to both main dashboards**, not just the separate chat-list pages
    — parents now see an unread count next to each teacher's name, and teachers see the same next
    to each parent's name, directly on their dashboard (so a missed notification is still visible
    next time they log in).
33. **Removed Aadhaar OCR verification from registration entirely.** It required the phone number
    typed at registration to appear verbatim in OCR'd text from the uploaded Aadhaar photo — but
    Aadhaar cards don't print a phone number field at all, so this check could essentially never
    pass for a real user. Registration is now just name + phone + OTP + face capture. Removed
    `pytesseract`/OCR from `requirement.txt`, `config.py`, and the `Dockerfile` (no longer needs
    the `tesseract-ocr` system package, which also makes the image smaller and the build faster).

## Fifth pass — critical ID-collision bug in chat, admin delete, blink hardening

34. **Critical: teacher/parent ID collisions were breaking chat message direction and scoping.**
    `Teacher` and `Parent` are separate database tables, each with their own independent
    auto-incrementing `id` column — so a Teacher and a Parent can (and, for early-registered
    accounts, very likely will) end up sharing the same numeric id (e.g. both `id = 1`). Every
    chat query and the message-direction display logic compared only raw `sender_id`/`receiver_id`
    integers, with no regard for which table that id actually referred to. When a collision
    occurred, messages became indistinguishable by direction (explains "all messages show as sent"
    for one teacher but not another) and unread-count / chat-history queries could pull in the
    wrong conversation entirely. The `Chat` model already stored `sender_role`/`receiver_role`
    correctly — the bug was that nothing actually filtered or compared using those columns. Fixed
    everywhere this pattern appeared: both chat message queries, both unread-count queries on each
    dashboard, both chat-list queries, the last-message-preview query, `socket_chat.py`'s
    `mark_seen()`, and the sent/left-right display logic in both chat templates (now checks
    `sender_role` alongside `sender_id`, not `sender_id` alone).
35. **Admin can now delete approved teachers and registered parents**, not just approve/reject
    pending signups. Deleting a teacher also removes their chat history. Deleting a parent removes
    their chat history, any linked `Student` records, and their registered face samples —
    important because leftover face samples under a deleted parent's old phone number would
    otherwise silently get mixed into a *new* registration if that phone number is ever reused,
    corrupting that new person's face match. Both actions require a confirmation dialog since
    they're destructive and not reversible.
36. **Hardened blink liveness detection** — a static photo held up to the camera could trigger a
    "blink" purely from natural hand-shake causing a single noisy frame of 0-detected-eyes.
    `BlinkTracker` now requires 3 *consecutive* frames agreeing on an eye state before accepting
    that state transition, filtering out single-frame noise. This raises the bar significantly but
    is still a lightweight heuristic, not a guarantee — a very deliberately/slowly moved photo, or
    a video replay, could still theoretically pass. A truly robust liveness system (3D depth,
    IR, or a trained anti-spoofing model) is out of scope for this project.



## UI/UX redesign

Full design-system pass across all 15 templates (`static/css/style.css` rewritten, `base.html`
rewritten). Palette: deep navy for auth/verification screens, warm marigold accent, paper-light
surfaces for dashboards/tables/chat. Consistent typography (Sora for headings, Inter for body),
consistent buttons/cards/forms/tables/chat bubbles across every screen, plus a "signal ring" brand
mark used consistently as the AROVA logo and in the face-verification progress UI.

Converted `role_select.html`, `teacher_login.html`, and `teacher_register.html` from standalone
HTML documents into the shared `base.html` template so styling is consistent app-wide.

## Sixth pass — blink detection regression fix

37. **Fixed a regression from the previous blink-hardening change that broke login for real
    users.** Requiring 3 *consecutive* closed-eye frames to confirm a blink was too strict — a
    genuine human blink (100-400ms) is often shorter than the ~300ms gap between captured frames,
    so it could show up in exactly one frame, never three in a row, meaning `blinked` could never
    become `True` for a real person. Rebalanced to an asymmetric scheme: confirming "eyes open"
    still requires 2 consecutive agreeing frames (resists pure single-frame noise starting the
    cycle), but "eyes closed" is accepted from a single frame, since that's genuinely how brief a
    real blink can be at this sample rate. Verified against simulated frame sequences: quick
    single-frame blinks and slower multi-frame blinks both now register correctly, while a user
    who never blinks still correctly fails. Worth being upfront about the tradeoff: this is a
    lightweight heuristic, not robust anti-spoofing — some noisy hand-held-photo sequences can
    still coincidentally satisfy it. True liveness detection (depth/IR/trained models) is out of
    scope for this project; what's here meaningfully raises the bar over a single frame flip
    without blocking legitimate logins.

## Seventh pass — registration/login diagnostics (no behavior tuning yet)

38. **Registration page no longer fails silently.** An empty first video frame (`videoWidth == 0`
    → browser sends `"data:,"`) used to crash `/save-face-sample` with an HTML 500; the page's
    `res.json()` then threw with no `.catch`, so the user saw nothing. Added `_decode_frame()`
    (returns `None` for empty/corrupt images), and the page now waits for a real video frame,
    chains requests instead of using `setInterval`, shows a reason for every failure (no face /
    empty frame / server error with HTTP status / session expired), stops after 60s with a
    "Try Again" button, and shows a small diagnostics line (camera resolution, tries, saved).
39. **`/finish-face-registration` reports failures** (training or DB commit) as JSON with the real
    exception text, instead of a bare 500. Starting the capture page now clears leftover
    `faces/<phone>/` samples from earlier abandoned attempts.
40. **Server logging.** `[register]` line per sample and `[verify]` line per login frame
    (face found, eye count, blink stage, predicted phone, LBPH confidence vs threshold, match).
    Dockerfile now sets `PYTHONUNBUFFERED=1` (previously `print()` output could be buffered and
    never appear in `docker run`/`docker logs`) and enables gunicorn access/error logs so HTTP
    500s are visible.
41. "Already registered" message now tells the user how to recover (admin removes the account).

### Known open issues found in review (NOT fixed yet — in priority order)
- **Face verification is not enforced server-side.** `/login` sets `session["role"]="parent"`
  before the scan and `/parent/dashboard` only checks role, so it can be reached without the scan.
  Needs a `face_verified` flag set only in `/verify-face` on success and checked by parent routes.
- **Teacher phone login bypass.** `/login` has a teacher branch that logs in by phone alone
  (no password, no `approved` check). `/teacher/attendance-report` has no auth guard at all.
- **Login client timing (`face_scan.html`).** 20s hard timeout vs 15s required hold that only
  starts after blink + match → match must begin within ~5s. Also `setInterval` requests overlap,
  racing on the cookie-stored blink state.
- **Blink tracker fragility.** Only exactly 0 eyes counts as closed; 1 detected eye resets
  progress; a frame with no face counts as "eyes closed"; eye cascade is face-size sensitive.
- **Socket.IO has no authentication** (IDs/roles trusted from client) and chat uses `innerHTML`
  (XSS).
- **OTPs are stored in the signed-but-readable session cookie**; login has no OTP step despite
  earlier documentation. Ensure `SECRET_KEY` is set to a real random value.

## Eighth pass — deep-learning face recognition, real authentication, hardening

42. **Deep-learning face pipeline** replaces OpenCV LBPH + Haar eye blink detection.
    `services/face_service.py` now runs two ONNX networks via ONNX Runtime (bundled in `models/`,
    ~16 MB, no downloads at runtime): SCRFD (face + 5 landmarks) and MobileFaceNet/ArcFace (512-d
    embeddings). No training step, no cached model to go stale; registering stores embeddings only
    (no face photos), deleting a parent deletes their folder. NOTE the InsightFace weights are
    licensed for non-commercial/research use — see `models/README.md`.
    Measured on real photos: same person on a different photo 0.72 (turned head), other people
    -0.14..0.19 across 48 faces; threshold 0.40. Existing parents registered with the old LBPH
    samples must be deleted by an admin and re-register (no embeddings exist for them).
43. **Blink liveness removed; random head-turn challenge added** (`services/face_login.py`).
    Recognise (frontal) -> server picks LEFT/RIGHT at random -> person turns that way (measured
    from landmarks: nose offset / eye distance, which a tilted flat photo cannot change) -> look
    straight and match again. Server-side state machine; browser only shows instructions. Login page
    coaches live with a turn gauge. Attack tests in the sandbox (static photo x40 frames, rocking
    photo, different person, different person doing the turn, wrong direction) all fail to log in.
    Limits documented in README: live video / several angled photos of the parent can still pass.
44. **Login bypass fixed.** `/login` no longer sets role/phone/id before the face check; only
    `login_phone` is remembered. `role`, `id` and `face_verified` are set in exactly one place
    (`/verify-face` success). All parent/teacher/admin routes now use `routes/decorators.py`
    (`parent_required`, `teacher_required`, `admin_required`) which redirect anonymous visitors to
    the right sign-in page and re-check the DB each request (deleted/unapproved users are kicked
    out immediately). `/teacher/attendance-report` was unguarded — now guarded.
45. **Teacher phone-only login removed** (it skipped password and approval). Teachers use Teacher
    ID + password only; login gives one generic error (no ID enumeration) and is rate-limited.
46. **Registration can no longer skip the OTP.** `/register-face`, `/save-face-sample` and
    `/finish-face-registration` now require an OTP-verified session (previously only the
    pre-OTP `pending_phone` was checked).
47. **OTPs moved out of the session cookie** into `services/otp_store.py` (server memory: 5-minute
    expiry, single-use, 5 guesses max). The cookie is signed but readable, so cookie-stored OTPs
    proved nothing. `secrets` used instead of `random`. OTP sends limited to 3 per number / 10 min.
    (DEMO_MODE still deliberately shows the code on the page.)
48. **Socket.IO authenticated.** Connections from signed-in users only; sender identity comes from
    the server session, never the client; the peer is validated (parent<->approved teacher);
    rooms are role-qualified; messages capped at 1000 chars. Client sends only `peer_id`.
49. **Chat XSS fixed** — bubbles are built with text nodes, not `innerHTML`.
50. **Session hardening.** Random `SECRET_KEY` if unset/placeholder (was a public default),
    HttpOnly + SameSite=Lax cookies, idle timeout (`SESSION_MINUTES`), `COOKIE_SECURE` option,
    session cleared on every login (no fixation), `Cache-Control: no-store` on signed-in pages,
    4 MB request cap, admin login rate-limited.
51. `tests/test_security.py` (18 tests) added; empty placeholder tests (incl. the OCR one) removed.
    `success.html` and README no longer mention Aadhaar/LBPH. `requirement.txt` adds onnxruntime.

### Still open / operational notes
- All limiter/OTP/face-attempt state is in process memory: correct for the single gunicorn worker
  the Dockerfile runs; move to Redis before running multiple workers.
- Thresholds were calibrated on stock photos, not your webcam. If real logins are too strict/lenient,
  read the `[verify]` log lines (score, head angle) and adjust the `FACE_*` env vars.

## Ninth pass — passive liveness (photo/screen detection)

52. **Real-world finding:** the head-turn challenge alone was fooled by a *physically tilted photo*
    of the parent (owner's `[verify]` log: yaw only reached -0.22..-0.25 vs the 0.20 threshold).
    The earlier claim that a tilted photo could not fake it was wrong - the sandbox test only
    rotated the image in-plane.
53. **Added a passive anti-spoofing network** (MiniFASNet V2 + V1SE ensemble, 2 x 1.7 MB ONNX, run
    with the existing ONNX Runtime - no new dependency). Every login frame is scored
    [paper photo, real, screen]; the AVERAGE real-probability over the last 3 frames must be
    >= `FACE_LIVENESS_MIN` (default 0.75) or the frame doesn't count; 10 such frames fail the attempt
    (and count toward the lock-out). Runs before identity matching. Each `[verify]` line now shows
    `live=` (and `real/paper/screen` on rejected frames).
    Evidence (sandbox, labelled samples from the Silent-Face project): 4/5 detectable fakes clearly
    caught (real-score 0.00-0.29); real faces 0.75-1.00; a well-lit held-up print of the SAME person
    scored 0.54-0.65 (rejected at 0.75, but only by a modest margin); one real low-res image scored 0.81.
    With the same held-up-photo attack: liveness OFF -> reaches the turn step (the reported hole);
    liveness ON -> rejected. Averaging over 3 frames was added after a single-frame cut-off
    wrongly rejected a low-quality real photo.
54. `tests/test_liveness_gate.py` (7 tests): live face completes login; identity-matching photo
    stopped; spoof failures feed the lock-out; one noisy frame doesn't reject a real person; one
    lucky frame doesn't admit a photo; wrong person still fails.

### Known limits of the above
- Calibrated on ~15 images, not the owner's webcam. Tune `FACE_LIVENESS_MIN` from real `live=` logs.
- Not a defence against 3D masks or a video stream injected into the browser.
- MediaPipe was deliberately NOT added: same weakness as the current landmarks (geometry from a 2D
  picture) plus a heavy, possibly conflicting dependency.
