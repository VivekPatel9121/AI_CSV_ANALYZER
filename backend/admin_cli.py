"""Local administrator account maintenance commands.

Passwords are prompted interactively and are never accepted as command-line
arguments, which keeps them out of shell history and process listings.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from backend.database.database import SessionLocal, init_db
from backend.database import repositories as repo
from backend.utils.auth import hash_password
from backend.database.models import UserSession


def reset_admin_password(*, username: str | None, email: str | None) -> int:
    init_db(setup_admin=False)
    with SessionLocal() as db:
        user = repo.get_user_by_email(db, email) if email else repo.get_user_by_username(db, username or "")
        if user is None or user.role != "ADMIN" or user.is_guest:
            print("No matching administrator account was found.", file=sys.stderr)
            return 1

        password = getpass.getpass("New administrator password (minimum 12 characters): ")
        confirmation = getpass.getpass("Confirm new password: ")
        if len(password) < 12:
            print("Password must be at least 12 characters.", file=sys.stderr)
            return 2
        if len(password) > 128:
            print("Password must be at most 128 characters.", file=sys.stderr)
            return 2
        if password != confirmation:
            print("The passwords did not match.", file=sys.stderr)
            return 2

        user.password_hash = hash_password(password)
        db.query(UserSession).filter(UserSession.user_id == user.id).delete(synchronize_session=False)
        db.commit()
        repo.log_user_activity(db, user_id=user.id, activity_type="admin_password_reset", activity_details="Administrator password reset using local CLI")
        print("Administrator password reset. Existing sessions were revoked.")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage an existing AI CSV Analyzer administrator account.")
    commands = parser.add_subparsers(dest="command", required=True)
    reset = commands.add_parser("reset-password", help="Set a new password for an existing administrator.")
    identity = reset.add_mutually_exclusive_group(required=True)
    identity.add_argument("--username", help="Existing administrator username")
    identity.add_argument("--email", help="Existing administrator email")
    args = parser.parse_args()
    return reset_admin_password(username=args.username, email=args.email)


if __name__ == "__main__":
    raise SystemExit(main())
