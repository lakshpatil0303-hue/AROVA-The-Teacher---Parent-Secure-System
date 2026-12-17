import os
import secrets
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, "secrets.env"))


# ----------------------------------------------------------------------------
# env helpers
# `docker run --env-file` does NOT strip trailing "# comments" the way
# python-dotenv does, so a line like  SESSION_MINUTES=120   # idle  would arrive
# as the string "120   # idle". Clean every value before using it.
# ----------------------------------------------------------------------------
def _clean(value):
    value = (value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    if " #" in value:
        value = value.split(" #", 1)[0].strip()
    return value


def env_str(name, default=""):
    return _clean(os.environ.get(name, default))


def env_bool(name, default=False):
    raw = env_str(name, "")
    return default if raw == "" else raw.lower() in ("1", "true", "yes", "on")


def env_int(name, default):
    try:
        return int(env_str(name, str(default)))
    except ValueError:
        return default


# Values that ship in the repo / examples and therefore must never be trusted
# as real secrets (anyone can read them on GitHub and forge login cookies, or
# sign in as the admin).
_PLACEHOLDER_KEYS = {"", "dev-key-change-me", "change-this-to-a-long-random-string"}
PLACEHOLDER_ADMIN_PASSWORDS = {"change-this-immediately", "admin", "admin123", "password", "12345678"}


def is_placeholder_admin_password(value):
    v = (value or "").strip().lower()
    return not v or v in PLACEHOLDER_ADMIN_PASSWORDS or v.startswith("change-this")


_env_key = env_str("SECRET_KEY")
SECRET_KEY_IS_RANDOM = _env_key in _PLACEHOLDER_KEYS

# Set by the Dockerfile. Used so a relative sqlite path (which would land
# INSIDE the container and vanish with it) can be caught instead of silently
# losing data.
IN_DOCKER = os.environ.get("AROVA_IN_DOCKER") == "1"
DOCKER_DATA_DIR = "/app/data"


def _is_relative_sqlite(uri):
    return uri.startswith("sqlite:///") and not uri.startswith("sqlite:////") and ":memory:" not in uri


_db_uri = env_str("DATABASE_URL")
DB_PATH_AUTOFIXED = False
if IN_DOCKER and (not _db_uri or _is_relative_sqlite(_db_uri)):
    _db_uri = "sqlite:///" + DOCKER_DATA_DIR + "/arova.db"      # -> /app/data/arova.db
    DB_PATH_AUTOFIXED = True


class Config:
    """Central app configuration, loaded from environment variables."""

    # If SECRET_KEY is unset or still a placeholder, use a random per-start key:
    # safe (cookies can't be forged) but everyone is signed out on each restart.
    # Set a real SECRET_KEY in config/secrets.env for stable sessions.
    SECRET_KEY = secrets.token_hex(32) if SECRET_KEY_IS_RANDOM else _env_key

    # Session cookie hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Set COOKIE_SECURE=true when serving over HTTPS.
    SESSION_COOKIE_SECURE = env_bool("COOKIE_SECURE", False)
    # Idle timeout: the session expires this long after the last request.
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=env_int("SESSION_MINUTES", 120))

    # Largest request body accepted (camera frames are ~50-300 KB).
    MAX_CONTENT_LENGTH = 4 * 1024 * 1024

    # CSRF protection for every POST (turn off only in automated tests).
    CSRF_ENABLED = env_bool("CSRF_ENABLED", True)

    # Number of reverse proxies in front of the app (0 = none). Needed so the
    # rate limiter sees each visitor's real IP instead of the proxy's.
    TRUST_PROXY = env_int("TRUST_PROXY", 0)

    # Database
    HOME_DIR = os.path.expanduser("~")
    DEFAULT_DB_PATH = "sqlite:///" + os.path.join(HOME_DIR, "arova.db")
    SQLALCHEMY_DATABASE_URI = _db_uri or DEFAULT_DB_PATH
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # SMS (Twilio) - leave unset locally to fall back to console-logged OTPs
    TWILIO_SID = env_str("TWILIO_SID")
    TWILIO_AUTH_TOKEN = env_str("TWILIO_AUTH_TOKEN")
    TWILIO_FROM_NUMBER = env_str("TWILIO_FROM_NUMBER")

    # Demo mode - shows the OTP directly on the page. That makes the OTP
    # worthless as proof of phone ownership: anyone could register someone
    # else's number or reset a teacher's password. DEFAULT IS OFF. Turn on
    # only on a private machine for a demo, never with real users.
    DEMO_MODE = env_bool("DEMO_MODE", False)

    # Admin bootstrap - used once, on startup, when no admin exists yet.
    # Leave the password blank to have a strong one generated and printed once
    # in the server log.
    ADMIN_BOOTSTRAP_USERNAME = env_str("ADMIN_BOOTSTRAP_USERNAME", "admin") or "admin"
    ADMIN_BOOTSTRAP_PASSWORD = env_str("ADMIN_BOOTSTRAP_PASSWORD")
