# AROVA — Secure Parent–Teacher Communication System

AROVA is a two-factor-authenticated communication platform for schools: parents
verify with OTP + a 15-second continuous face scan, then get a dashboard for
attendance, notices, and real-time chat with teachers.

## Setup

**Requirements:** Python 3.11 or 3.12 (not 3.13/3.14 — OpenCV wheels aren't
reliable on the newest Python yet).

> ⚠️ Avoid installing/running this from inside a OneDrive-synced folder.
> OneDrive sync + Windows Application Control policies commonly block native
> DLLs (numpy/opencv) from loading. Use a plain local path like `C:\Projects\AROVA`.

```bash
# 1. Clone and enter the project
git clone <your-repo-url>
cd AROVA

# 2. Create and activate a virtual environment
py -3.11 -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS/Linux

# 3. Install dependencies
pip install -r requirement.txt

# 4. Configure secrets
copy config\secrets.env.example config\secrets.env   # Windows
# cp config/secrets.env.example config/secrets.env   # macOS/Linux
# then edit config/secrets.env with your own values (see below)

# 5. Run
python app.py
```

The app starts on the URL Flask/Socket.IO prints in the terminal (default
`http://127.0.0.1:5000`).

### Configuring SMS (Twilio)

Registration OTPs are sent via Twilio. Set `TWILIO_SID`, `TWILIO_AUTH_TOKEN`,
and `TWILIO_FROM_NUMBER` in `config/secrets.env` (get these from your Twilio
console). If left blank, the app falls back to printing the OTP to the
console — handy for local development without a Twilio account, but **not**
something you want in production.

### Configuring the admin account

On first run, when the database has no admin yet, the app creates one. Put a
strong `ADMIN_BOOTSTRAP_PASSWORD` in `config/secrets.env`, **or leave it blank**
and a random 16-character password is generated and printed **once** in the
server log (`docker logs <container>`). Placeholder or short passwords (such as
`change-this-immediately`) are never used.

Change the password at any time (also fixes an old database whose admin still
has a placeholder password; the app warns at startup if that is the case):

```
docker exec -it <container> python manage.py set-admin-password
# or without a terminal prompt:
docker exec -e ADMIN_NEW_PASSWORD="a-long-new-password" <container> python manage.py set-admin-password
```

The admin login isn't linked anywhere in the UI on purpose; go to
`/admin/login` directly.

New teacher registrations are **pending until an admin approves them** from
the admin dashboard — they can't log in until then.

## Project structure

```
app.py                 Flask app entrypoint, Socket.IO wiring, admin bootstrap
config/
  config.py            Loads settings from config/secrets.env
  secrets.env           Local secrets — never commit real values
Database/
  models.py            SQLAlchemy models (Parent, Teacher, Admin, Student, Chat, Notice, Attendance)
routes/
  auth_routes.py       Registration, OTP, browser-based face capture/verification, login
  decorators.py        Login guards (parent_required / teacher_required / admin_required)
  parent_routes.py     Parent dashboard, chat
  teacher_routes.py    Teacher dashboard, attendance, notices, chat
  admin_routes.py       Admin login, teacher approval
services/
  face_service.py       Deep-learning face detection + recognition (ONNX Runtime): landmarks, embeddings, enrolment
  face_login.py         Face-login state machine: identity match + random head-turn liveness challenge
  otp_store.py          Server-side one-time codes (expiring, single-use, attempt-limited)
  rate_limit.py         Sliding-window limiter (failed logins, OTP sends, face attempts)
  sms_service.py         Sends OTPs via Twilio (falls back to console logging if unconfigured)
socket_chat.py          Real-time chat + read-receipts (Socket.IO event handlers)
templates/              Jinja2 templates (all under one design system, see static/css/style.css)
static/css/style.css    Design system (colors, type, components)
local_dev_tools/         Standalone desktop-webcam scripts — NOT used by the deployed app, see its README
models/                 The two face neural networks (.onnx) — see models/README.md for the licence
faces/<phone>/           Each parent's face embeddings (numbers, not photos) — gitignored
tests/test_security.py   Regression tests for the login guards, OTP, sockets and chat
Dockerfile, Procfile     Deployment (see below)
```

## Security notes

- `config/secrets.env`, the SQLite database, and anything under `faces/` are
  gitignored on purpose — they contain secrets or personal (biometric) data
  and should never be committed. `faces/` holds face *embeddings*, not photos,
  but they are still biometric data: keep that volume private.
- If an Aadhaar image or other personal ID was committed to this repo in the
  past, it's still in git history even after deleting the file. Remove it with
  `git filter-repo` (or BFG Repo-Cleaner) and force-push, then rotate anything
  that might have been exposed.
- **Sign-in model.** A parent is signed in only after the face check passes
  (the `face_verified` session flag is set in exactly one place). Every
  protected page is wrapped in a login guard that redirects to the sign-in page
  and re-checks the database each request. Set a long random `SECRET_KEY` — if
  it's missing the app uses a random one per start (safe, but signs everyone out
  on each restart).

## How face login works

1. **Registration** — after the OTP, the browser sends webcam frames. The
   server runs a face-detection network (SCRFD) and keeps only clear,
   single-person, front-facing frames; a recognition network
   (MobileFaceNet/ArcFace) turns each into a 512-number embedding. Only the
   embeddings are stored.
2. **Login, step 1 — is it a live face?** Every webcam frame goes through a
   passive anti-spoofing network (MiniFASNet) that looks at skin/print/screen
   texture and scores how likely the face is REAL rather than a printed photo or a
   phone/monitor. The score is averaged over the last 3 frames and must be >= 0.75.
   A photo held up, tilted or moved fails here, even though its identity matches.
3. **Login, step 2 — who is it?** The live face's embedding is compared with
   the stored ones (cosine similarity >= 0.40).
4. **Login, step 3 — a second, active check.** The server randomly picks LEFT or
   RIGHT and asks the person to turn their head that way (measured from facial
   landmarks), then look straight again and match once more. Six failed
   attempts in 10 minutes lock that number for a few minutes.

Limits, stated plainly:
- The head-turn alone was **not** enough: a physically tilted photo can fool it
  (found in real testing). The passive anti-spoofing network is what stops
  photos; the head-turn is a second layer.
- The anti-spoofing network is not perfect. In testing it clearly caught
  screens and most prints, but a well-lit printed photo held close scored
  ~0.55-0.65 "real" (vs 0.75-1.00 for real faces), so the 0.75 cut-off leaves a
  modest margin. It was calibrated on ~15 images, **not your webcam** - check
  the `live=` value in the `[verify]` log for real vs photo attempts and tune
  `FACE_LIVENESS_MIN`. It will not stop 3D masks or video injected into the
  browser, and poor lighting or a very low-quality webcam can cause real users
  to be rejected.
- Thresholds can be tuned without code changes: `FACE_LIVENESS_MIN`,
  `FACE_LIVENESS_ENABLED`, `FACE_MATCH_THRESHOLD`, `FACE_TURN_MIN`,
  `FACE_FRONTAL_MAX`, `FACE_TURN_MATCH_MIN`. Every login frame is logged as a
  `[verify]` line showing identity score, head angle and liveness.

## Deployment

A few things about this project specifically won't work out of the box on a
typical hosting platform — here's what to know before you deploy:

**Use the provided `Dockerfile`.** It installs the graphics libraries OpenCV's
compiled extensions expect even in headless mode. If your host supports
Docker deploys (Render, Railway, Fly.io, DigitalOcean App Platform,
AWS/GCP/Azure container services), point it at this Dockerfile and you're set.

### Running with Docker on your own machine (data that survives)

```powershell
docker build -t arova .
docker run --rm -p 5000:5000 `
  --env-file config\secrets.env `
  -v "${PWD}\data:/app/data" `
  -v "${PWD}\faces:/app/faces" `
  arova
```

* `config/secrets.env` is deliberately **not** copied into the image
  (`.dockerignore`); it reaches the container through `--env-file`.
* The two `-v` mounts are what make the database (`/app/data/arova.db`) and the
  registered faces survive. The app prints a `[security] WARNING` at startup if
  either folder is not a mounted volume, and forces a relative `DATABASE_URL`
  to `/app/data/arova.db` instead of silently keeping it inside the container.
* In `secrets.env` keep comments on their own line: `--env-file` does not
  understand trailing `# comments`.
* `DEMO_MODE` must stay `false`. With it on, every OTP is printed on the web
  page and anyone can register someone else's phone number. Without Twilio,
  OTPs appear in `docker logs`, which is enough for testing.
* Behind a reverse proxy set `TRUST_PROXY=1` so rate limits see real visitor
  addresses.

**The face camera requires HTTPS.** Browsers block `getUserMedia` (camera
access) on any page that isn't `https://` or `localhost`. Most PaaS providers
give you HTTPS automatically; if you're on a bare VPS, put it behind a
reverse proxy (nginx/Caddy) with Let's Encrypt.

**Local file storage won't survive restarts on most hosts.** SQLite
(`arova.db`) and the registered face embeddings (`faces/`) live on local disk. Many platforms
(Heroku dynos, Render's free tier, most container services by default) wipe
local disk on every deploy or restart — you'll lose all registered users and
faces. Before going live with real users:
  - Attach a **persistent volume/disk** if your host offers one (Render Disks,
    Railway Volumes, Fly.io Volumes), *or*
  - Migrate the database to a managed Postgres instance (set `DATABASE_URL`
    in `config/secrets.env`; SQLAlchemy just needs the connection string
    changed) and move face/ID images to object storage (S3-compatible).

**The old desktop-webcam scripts don't run on a server at all.**
`local_dev_tools/*.py` open your local machine's camera directly
(`cv2.VideoCapture(0)`) and pop up a GUI window (`cv2.imshow`). They aren't
imported by the deployed app anymore (registration and login both use the
browser-based flow now), but don't try to run them on a server — there's no
camera or display there.

**Scaling past one worker needs a message queue.** `Flask-SocketIO` with more
than one process (e.g. `gunicorn -w 4`) needs a shared message queue (Redis)
so chat messages reach clients connected to a different worker. The provided
`Procfile`/`Dockerfile` run a single worker, which is fine to start with —
add `message_queue="redis://..."` to the `SocketIO(...)` call in `app.py`
if you scale up.

**Set real environment variables on your host**, don't ship `secrets.env`.
Set `SECRET_KEY`, `DATABASE_URL`, `TWILIO_*`, and `ADMIN_BOOTSTRAP_*` in your
platform's dashboard/secrets manager. Make sure `FLASK_DEBUG=false` in
production (the Dockerfile already sets this).

## Status

Core flows implemented: registration with phone OTP, browser-based
deep-learning face registration, face login with a random head-turn liveness
check, login guards on every protected page, admin-gated teacher approval,
parent/teacher dashboards, attendance, notices, and authenticated real-time
chat with read receipts via Socket.IO.

Run the regression tests with `python -m unittest discover -s tests -t . -v`
(or `python -m pytest tests`).

---
Author — Laksh Patil

