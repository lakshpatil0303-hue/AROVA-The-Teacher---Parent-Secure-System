import os
import string
import secrets

# Cap how many pixels OpenCV will decode, BEFORE cv2 is imported anywhere (a tiny
# crafted JPEG could otherwise allocate gigabytes). See services/imaging.py.
os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", "16000000")

from flask import Flask, render_template, session
from flask_socketio import SocketIO

from config.config import Config, is_placeholder_admin_password
from routes.auth_routes import auth_bp
from routes.parent_routes import parent_bp
from routes.teacher_routes import teacher_bp
from routes.admin_routes import admin_bp
from Database.models import db, Admin
from socket_chat import register_socket_events
from services import csrf, startup_checks


# ======================
# CREATE APP
# ======================
app = Flask(__name__)
app.config.from_object(Config)


if app.config.get("TRUST_PROXY"):
    # Behind a reverse proxy every request would otherwise appear to come from
    # the proxy's address, which breaks per-IP rate limiting.
    from werkzeug.middleware.proxy_fix import ProxyFix
    n = app.config["TRUST_PROXY"]
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n)

csrf.init_app(app)
startup_checks.check_settings()
startup_checks.check_persistence()


# ======================
# DATABASE INIT
# ======================
db.init_app(app)

def _prepare_sqlite_folder(uri):
    """Creates the folder for a file-based sqlite database if it is missing."""
    if uri.startswith("sqlite:///") and ":memory:" not in uri:
        folder = os.path.dirname(os.path.abspath(uri[len("sqlite:///"):]))
        os.makedirs(folder, exist_ok=True)


_prepare_sqlite_folder(app.config["SQLALCHEMY_DATABASE_URI"])

with app.app_context():
    db.create_all()

    # Bootstrap the first admin account if none exists yet. A blank or
    # placeholder password is never used: a strong one is generated instead and
    # shown ONCE in the server log (change it with manage.py set-admin-password).
    if not Admin.query.first():
        password = Config.ADMIN_BOOTSTRAP_PASSWORD
        generated = not password or is_placeholder_admin_password(password) or len(password) < 8
        if generated:
            password = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(16))
        bootstrap_admin = Admin(username=Config.ADMIN_BOOTSTRAP_USERNAME)
        bootstrap_admin.set_password(password)
        db.session.add(bootstrap_admin)
        db.session.commit()
        print(f"[app] Created initial admin account: {Config.ADMIN_BOOTSTRAP_USERNAME}", flush=True)
        if generated:
            print("[app] ============================================================\n"
                  f"[app]  GENERATED ADMIN PASSWORD (shown once): {password}\n"
                  "[app]  Change it:  docker exec -it <container> python manage.py set-admin-password\n"
                  "[app] ============================================================", flush=True)

    startup_checks.check_admin_passwords(Admin)


# ======================
# SOCKET.IO (ONLY ONCE)
# ======================
socketio = SocketIO(app)


# ======================
# FACE MODELS (load once at startup so the first login isn't slow)
# ======================
from services import face_service
if os.environ.get("AROVA_SKIP_PRELOAD") != "1":      # manage.py skips it: it never touches faces
    face_service.preload()


_CSP = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
        "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; connect-src 'self' ws: wss:; object-src 'none'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


@app.after_request
def security_headers(response):
    response.headers.setdefault("Content-Security-Policy", _CSP)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
    return response


@app.after_request
def no_cache_for_signed_in_pages(response):
    # Stops the browser Back button from re-showing a dashboard from cache
    # after logout.
    if session.get("role"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ======================
# HOME ROUTE
# ======================
@app.route("/")
def home():
    return render_template("role_select.html")


# ======================
# REGISTER BLUEPRINTS
# ======================
app.register_blueprint(auth_bp)
app.register_blueprint(parent_bp)
app.register_blueprint(teacher_bp)
app.register_blueprint(admin_bp)


# ======================
# SOCKET EVENTS
# ======================
register_socket_events(socketio)


# ======================
# RUN SERVER
# ======================
if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_DEBUG", "true").lower() == "true"
    socketio.run(app, debug=debug_mode)
