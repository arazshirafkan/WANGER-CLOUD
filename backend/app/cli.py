"""Operator commands: ``python -m app.cli <command>``."""

import argparse
import base64
import os
import secrets

from sqlalchemy import delete, select

from app.audit import audit
from app.db import session_scope
from app.models import AuthSession, User
from app.security.passwords import hash_password
from app.services import credentials


def reset_password(email: str) -> str:
    """Recovery for a locked-out user. There is no email delivery, so an operator passes the password on."""
    password = secrets.token_urlsafe(18)
    with session_scope() as db:
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if not user:
            raise SystemExit("No account has this email")
        user.password_hash = hash_password(password)
        db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
        audit(db, "user.password_reset", org_id=None, actor_id=None, target=user)
    return password


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate-key", help="Print a new encryption key")
    generate.add_argument("version", help="Label for the key, e.g. 2027a")
    commands.add_parser("rotate-credentials", help="Re-encrypt credentials with the first configured key")
    reset = commands.add_parser("reset-password", help="Set a random password and end all sessions of a user")
    reset.add_argument("email")
    args = parser.parse_args(argv)
    if args.command == "generate-key":
        print(f"{args.version}:{base64.b64encode(os.urandom(32)).decode()}")
    elif args.command == "reset-password":
        print(f"New password: {reset_password(args.email)}")
    else:
        with session_scope() as db:
            count = credentials.rotate_all(db)
        print(f"Re-encrypted {count} credential(s)")


if __name__ == "__main__":
    main()
