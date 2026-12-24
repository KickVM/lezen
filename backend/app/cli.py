"""Command-line interface for Lezen: account management and scheduled jobs."""

import argparse
import getpass
import json
import sys

from sqlalchemy import delete, select

from app.auth.security import hasher, lock_user
from app.core.database import SessionLocal, utcnow
from app.core.jobs import recorded
from app.reading import job as reading_job
from app.users.models import User, UserSession
from app.widget.models import revoke_widget_tokens

MIN_PASSWORD = 10
MAX_PASSWORD = 500  # same limit as the login form and password change
MAX_EMAIL = 254
MAX_NAME = 120


def read_password(args: argparse.Namespace) -> str:
    """The new password: from --password, the first line of stdin, or typed without echo.

    --password stays for compatibility but lands in the shell history and the process list;
    --password-stdin or the prompt keep it out of both.
    """
    if args.password is not None:
        return args.password
    if args.password_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("Nieuw wachtwoord: ")
    if getpass.getpass("Herhaal het wachtwoord: ") != first:
        raise ValueError("De wachtwoorden zijn niet gelijk.")
    return first


def checked_password(args: argparse.Namespace) -> str | None:
    try:
        password = read_password(args)
    except (ValueError, EOFError, KeyboardInterrupt) as exc:
        print(str(exc) or "Geen wachtwoord ingevoerd.", file=sys.stderr)
        return None
    if len(password) < MIN_PASSWORD:
        print(f"Wachtwoord moet minimaal {MIN_PASSWORD} tekens bevatten.", file=sys.stderr)
        return None
    if len(password) > MAX_PASSWORD:
        print(f"Wachtwoord mag hooguit {MAX_PASSWORD} tekens bevatten.", file=sys.stderr)
        return None
    return password


def checked_email(value: str) -> str | None:
    email = value.strip().lower()
    if not email or len(email) > MAX_EMAIL or "@" not in email[1:-1]:
        print("Geef een geldig e-mailadres (hooguit 254 tekens).", file=sys.stderr)
        return None
    return email


def cmd_create_user(args: argparse.Namespace) -> int:
    email = checked_email(args.email)
    if email is None:
        return 1
    name = (args.name or "").strip()
    if len(name) > MAX_NAME:
        print(f"Naam mag hooguit {MAX_NAME} tekens bevatten.", file=sys.stderr)
        return 1
    password = checked_password(args)
    if password is None:
        return 1
    with SessionLocal() as db:
        existing = db.scalar(select(User).where(User.email == email))
        if existing is not None:
            print(f"Account bestaat al: {email}", file=sys.stderr)
            return 1
        user = User(
            email=email,
            name=name or email.split("@", 1)[0][:MAX_NAME],
            password_hash=hasher.hash(password),
            is_active=True,
        )
        db.add(user)
        db.commit()
        print(json.dumps({"id": user.id, "email": user.email, "name": user.name}))
    return 0


def cmd_reset_password(args: argparse.Namespace) -> int:
    email = checked_email(args.email)
    if email is None:
        return 1
    password = checked_password(args)
    if password is None:
        return 1
    with SessionLocal() as db:
        found = db.scalar(select(User.id).where(User.email == email))
        # Same lock as login and widget codes: nothing created just before the reset survives it.
        user = lock_user(db, found) if found else None
        if user is None:
            print(f"Account niet gevonden: {email}", file=sys.stderr)
            return 1
        user.password_hash = hasher.hash(password)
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


def add_password_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--password-stdin", action="store_true",
        help="Lees het wachtwoord van de eerste regel van stdin",
    )
    group.add_argument(
        "--password", help="Wachtwoord als argument (komt in de shellgeschiedenis; liever niet)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Lezen beheer-CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create-user", help="Maak een nieuw account aan")
    p_create.add_argument("--email", required=True)
    add_password_options(p_create)
    p_create.add_argument("--name", default="")
    p_create.set_defaults(func=cmd_create_user)

    p_reset = sub.add_parser("reset-password", help="Stel het wachtwoord opnieuw in")
    p_reset.add_argument("--email", required=True)
    add_password_options(p_reset)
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
