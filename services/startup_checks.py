"""Loud warnings at startup for the mistakes that have bitten this project."""

import os

from config.config import (Config, IN_DOCKER, DOCKER_DATA_DIR, DB_PATH_AUTOFIXED,
                           SECRET_KEY_IS_RANDOM, PLACEHOLDER_ADMIN_PASSWORDS)


def _warn(msg):
    print(f"[security] WARNING: {msg}", flush=True)


def _db_file(uri):
    if uri.startswith("sqlite:///"):
        return uri[len("sqlite:///"):]            # '/app/data/arova.db' for 4 slashes
    return None


def check_persistence():
    """Docker only: the database and the face data must be on mounted folders,
    otherwise they vanish with the container."""
    if not IN_DOCKER:
        return
    if DB_PATH_AUTOFIXED:
        print(f"[app] DATABASE_URL was empty or a relative path (it would live inside the "
              f"container). Using {DOCKER_DATA_DIR}/arova.db instead.", flush=True)

    path = _db_file(Config.SQLALCHEMY_DATABASE_URI)
    if path and not os.path.abspath(path).startswith(DOCKER_DATA_DIR + "/"):
        _warn(f"the database is at {path}, which is NOT under {DOCKER_DATA_DIR}. It will be lost "
              f"when the container is removed. Set DATABASE_URL=sqlite:////app/data/arova.db.")

    for folder, what in ((DOCKER_DATA_DIR, "the database"), ("/app/faces", "registered face data")):
        if os.path.isdir(folder) and not os.path.ismount(folder):
            _warn(f"{folder} is not a mounted volume, so {what} will be lost when the container is "
                  f"removed. Add  -v \"<your folder>:{folder}\"  to docker run.")


def check_settings():
    if SECRET_KEY_IS_RANDOM:
        _warn("SECRET_KEY is not set (or is a placeholder). Using a random key for this run - everyone is "
              "signed out whenever the server restarts. Set a long random SECRET_KEY in config/secrets.env.")
    if Config.DEMO_MODE:
        _warn("DEMO_MODE is ON: OTPs are shown on the web page, so anyone can register any phone number "
              "or reset a teacher's password. Never run this way with real users.")
    if not (Config.TWILIO_SID and Config.TWILIO_AUTH_TOKEN and Config.TWILIO_FROM_NUMBER) and not Config.DEMO_MODE:
        print("[app] No SMS provider configured: OTPs are printed in this log (docker logs).", flush=True)
    if not Config.SESSION_COOKIE_SECURE:
        print("[app] COOKIE_SECURE is false - fine for http://localhost, set it to true behind HTTPS.", flush=True)


def check_admin_passwords(Admin):
    """Warn if any admin still has a published placeholder password."""
    candidates = set(PLACEHOLDER_ADMIN_PASSWORDS)
    if Config.ADMIN_BOOTSTRAP_PASSWORD:
        candidates.add(Config.ADMIN_BOOTSTRAP_PASSWORD)
    for admin in Admin.query.all():
        if any(admin.check_password(p) for p in candidates):
            _warn(f"admin '{admin.username}' still has a placeholder/known password. Change it now:\n"
                  f"          docker exec -it <container> python manage.py set-admin-password")
