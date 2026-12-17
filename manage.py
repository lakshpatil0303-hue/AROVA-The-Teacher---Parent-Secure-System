"""Admin maintenance commands.

  python manage.py set-admin-password [--username admin]

In Docker (interactive terminal needed for the hidden password prompt):
  docker exec -it <container> python manage.py set-admin-password

Non-interactive alternative:
  docker exec -e ADMIN_NEW_PASSWORD="..." <container> python manage.py set-admin-password
"""

import os
import sys
import getpass
import argparse

os.environ["AROVA_SKIP_PRELOAD"] = "1"      # we never touch faces here; skip loading the models
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import app                          # noqa: E402
from Database.models import db, Admin        # noqa: E402
from config.config import is_placeholder_admin_password   # noqa: E402

MIN_LEN = 10


def set_admin_password(username):
    password = os.environ.get("ADMIN_NEW_PASSWORD")
    if password is None:
        password = getpass.getpass(f"New password for admin '{username}': ")
        if password != getpass.getpass("Repeat it: "):
            sys.exit("The two entries don't match. Nothing changed.")

    if len(password) < MIN_LEN:
        sys.exit(f"Use at least {MIN_LEN} characters. Nothing changed.")
    if is_placeholder_admin_password(password):
        sys.exit("That is a well-known placeholder password. Choose another. Nothing changed.")

    with app.app_context():
        admin = Admin.query.filter_by(username=username).first()
        created = admin is None
        if created:
            admin = Admin(username=username)
            db.session.add(admin)
        admin.set_password(password)
        db.session.commit()
    print(f"Admin '{username}' {'created' if created else 'password updated'}.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("set-admin-password")
    sp.add_argument("--username", default="admin")
    args = ap.parse_args()
    if args.cmd == "set-admin-password":
        set_admin_password(args.username)
