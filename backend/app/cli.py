"""Command-line interface for Lezen: account management and scheduled jobs."""

import argparse
import json
import sys

from sqlalchemy import delete, select

from app.auth.security import hasher, lock_user
from app.core.database import SessionLocal, utcnow
from app.core.jobs import recorded
from app.reading import job as reading_job
from app.users.models import User, UserSession
from app.widget.models import revoke_widget_tokens


def cmd_create_user(args: argparse.Namespace) -> int:
    email = args.email.strip().lower()
    if len(args.password) < 10:
        print("Wachtwoord moet minimaal 10 tekens bevatten.", file=sys.stderr)
        return 1
    with SessionLocal() as db:
        existing = db.scalar(select(User).where(User.email == email))
        if existing is not None:
            print(f"Account bestaat al: {email}", file=sys.stderr)
            return 1
        user = User(
            email=email,
            name=(args.name or "").strip() or email.split("@", 1)[0],
            password_hash=hasher.hash(args.password),
            is_active=True,
        )
        db.add(user)
        db.commit()
        print(json.dumps({"id": user.id, "email": user.email, "name": user.name}))
    return 0


def cmd_reset_password(args: argparse.Namespace) -> int:
    email = args.email.strip().lower()
    if len(args.password) < 10:
        print("Wachtwoord moet minimaal 10 tekens bevatten.", file=sys.stderr)
        return 1
    with SessionLocal() as db:
        found = db.scalar(select(User.id).where(User.email == email))
        # Same lock as login and widget codes: nothing created just before the reset survives it.
        user = lock_user(db, found) if found else None
        if user is None:
            print(f"Account niet gevonden: {email}", file=sys.stderr)
            return 1
        user.password_hash = hasher.hash(args.password)
        user.updated_at = utcnow()
        db.execute(delete(UserSession).where(UserSession.user_id == user.id))
        revoke_widget_tokens(db, user.id)
        db.commit()
        print(json.dumps({"email": user.email, "status": "password_updated"}))
    return 0


def cmd_list_users(_args: argparse.Namespace) -> int:
    with SessionLocal() as db:
        users = db.scalars(select(User).order_by(User.created_at, User.email)).all()
        print(
            json.dumps(
                [
                    {"id": u.id, "email": u.email, "name": u.name, "is_active": u.is_active}
                    for u in users
                ]
            )
        )
    return 0


def cmd_delete_user(args: argparse.Namespace) -> int:
    email = args.email.strip().lower()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            print(f"Account niet gevonden: {email}", file=sys.stderr)
            return 1
        db.delete(user)
        db.commit()
        print(json.dumps({"email": email, "status": "deleted"}))
    return 0


def cmd_run_jobs(args: argparse.Namespace) -> int:
    with SessionLocal() as db, recorded("reading_scheduled", "cli") as run:
        summary = run["summary"] = reading_job.run_all(db, bodies=not args.no_bodies)
    print(json.dumps(summary))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Lezen beheer-CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create-user", help="Maak een nieuw account aan")
    p_create.add_argument("--email", required=True)
    p_create.add_argument("--password", required=True)
    p_create.add_argument("--name", default="")
    p_create.set_defaults(func=cmd_create_user)

    p_reset = sub.add_parser("reset-password", help="Stel het wachtwoord opnieuw in")
    p_reset.add_argument("--email", required=True)
    p_reset.add_argument("--password", required=True)
    p_reset.set_defaults(func=cmd_reset_password)

    p_list = sub.add_parser("list-users", help="Toon alle accounts")
    p_list.set_defaults(func=cmd_list_users)

    p_delete = sub.add_parser("delete-user", help="Verwijder een account en bijbehorende data")
    p_delete.add_argument("--email", required=True)
    p_delete.set_defaults(func=cmd_delete_user)

    p_jobs = sub.add_parser("run-jobs", help="Haal feeds, nieuwsbrieven en volledige tekst op")
    p_jobs.add_argument("--no-bodies", action="store_true", help="Sla volledige tekst over")
    p_jobs.set_defaults(func=cmd_run_jobs)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
