"""python -m app.cli create-admin --email admin@local [--password ...]
python -m app.cli reembed --model w600k_mbf
python -m app.cli retention"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import func, select


def create_admin(email: str, password: str | None, role: str) -> int:
    from .db.models import AuditLog, User
    from .db.session import SessionLocal
    from .security import hash_password

    pw = password or os.environ.get("ADMIN_PASSWORD")
    if not pw:
        pw = getpass.getpass("Password: ")
        if pw != getpass.getpass("Repeat: "):
            print("passwords differ", file=sys.stderr)
            return 1
    if len(pw) < 10:
        print("password must be at least 10 characters", file=sys.stderr)
        return 1
    db = SessionLocal()
    try:
        u = db.execute(select(User).where(func.lower(User.email) == email.lower())).scalar_one_or_none()
        if u:
            u.password_hash, u.role = hash_password(pw), role
            action = "user.reset"
        else:
            u = User(email=email.lower(), password_hash=hash_password(pw), role=role)
            db.add(u)
            action = "user.create"
        db.flush()
        db.add(AuditLog(user_id=None, action=action, target=str(u.id), detail={"email": u.email, "via": "cli"}))
        db.commit()
        print(f"{role} {u.email} ready")
        return 0
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    from .security import setup_logging

    setup_logging()
    ap = argparse.ArgumentParser(prog="python -m app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("create-admin")
    a.add_argument("--email", required=True)
    a.add_argument("--password", help="or ADMIN_PASSWORD env; prompted if absent")
    a.add_argument("--role", default="admin", choices=["admin", "viewer"])
    r = sub.add_parser("reembed", help="recompute every template from stored crops")
    r.add_argument("--model", required=True)
    sub.add_parser("retention", help="run the retention job now")
    args = ap.parse_args(argv)
    if args.cmd == "create-admin":
        return create_admin(args.email, args.password, args.role)
    if args.cmd == "reembed":
        from .services.reembed import reembed

        print(reembed(args.model, lambda d, t: print(f"\r{d}/{t}", end="", flush=True)))
        return 0
    if args.cmd == "retention":
        from .services.retention import run_once

        print(run_once())
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
