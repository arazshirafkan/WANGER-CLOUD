"""Operator commands: ``python -m app.cli <command>``."""

import argparse
import base64
import os

from app.db import session_scope
from app.services import credentials


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate-key", help="Print a new encryption key")
    generate.add_argument("version", help="Label for the key, e.g. 2027a")
    commands.add_parser("rotate-credentials", help="Re-encrypt credentials with the first configured key")
    args = parser.parse_args()
    if args.command == "generate-key":
        print(f"{args.version}:{base64.b64encode(os.urandom(32)).decode()}")
    else:
        with session_scope() as db:
            count = credentials.rotate_all(db)
        print(f"Re-encrypted {count} credential(s)")


if __name__ == "__main__":
    main()
