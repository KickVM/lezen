"""Argon2id passwords, HttpOnly session cookies and Origin enforcement."""

import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import aware, get_db, utcnow
from app.users.models import User, UserSession

hasher = PasswordHasher()


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# Checked for unknown or inactive accounts, so they take as long as a wrong password.
DUMMY_HASH = hasher.hash(secrets.token_urlsafe(24))


_SYSTEMS = (
    ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
    ("CrOS", "ChromeOS"), ("Macintosh", "Mac"), ("Mac OS X", "Mac"), ("Linux", "Linux"),
)
_BROWSERS = (
    ("Edg/", "Edge"), ("EdgiOS", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
    ("FxiOS", "Firefox"), ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"),
)


def device_label(user_agent: str | None) -> str | None:
    """A coarse, recognisable label like "Safari op iPhone"; the User-Agent itself is not kept.

    The iPhone homescreen app and Scriptable send no "Safari/" token: then only the system.
    """
    agent = (user_agent or "")[:512]
    system = next((name for token, name in _SYSTEMS if token in agent), None)
    browser = next((name for token, name in _BROWSERS if token in agent), None)
    if system and browser:
        return f"{browser} op {system}"
    return system or browser


def create_session(
    db: Session, user: User, request: Request | None = None, method: str = "password"
) -> str:
    """A new session. A session this browser still presents is ended in the same transaction: a
    second login replaces it instead of leaving it behind as a seemingly other device."""
    settings = get_settings()
    if request is not None:
        previous = request.cookies.get(settings.cookie_name)
        if previous:
            db.execute(delete(UserSession).where(UserSession.token_hash == token_digest(previous)))
    token = secrets.token_urlsafe(32)
    now = utcnow()
    session = UserSession(
        user_id=user.id,
        token_hash=token_digest(token),
        expires_at=now + timedelta(days=settings.session_days),
        created_at=now,
        last_seen_at=now,
        device=device_label(request.headers.get("user-agent")) if request is not None else None,
        method=method,
    )
    db.add(session)
    return token


# last_seen_at is written at most this often, so an open app does not write on every request.
SEEN_EVERY = timedelta(hours=1)


def prune_sessions(db: Session, now=None) -> int:
    """Remove expired sessions, also of devices that never come back."""
    result = db.execute(delete(UserSession).where(UserSession.expires_at <= (now or utcnow())))
    db.commit()
    return result.rowcount or 0


def lock_user(db: Session, user_id: str) -> User | None:
    """Lock the account row for the rest of the transaction and reload it from the database.

    Login, password change, password reset and widget-code creation all take this lock before
    they check and write credentials. Whoever comes second then sees the committed result of the
    first: a login that verified an old password cannot store a session after a reset, and a reset
    always ends sessions or codes that were created just before it.
    """
    return db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def lock_session_user(request: Request, db: Session, user: User) -> User:
    """Lock the account of a request that already passed ``current_user`` and check again.

    Between authentication and the write a password change or reset may have ended this session.
    """
    locked = lock_user(db, user.id)
    token = request.cookies.get(get_settings().cookie_name) or ""
    session = db.scalar(
        select(UserSession.id).where(
            UserSession.token_hash == token_digest(token), UserSession.user_id == user.id
        )
    )
    if locked is None or not locked.is_active or session is None:
        raise HTTPException(status_code=401, detail="Je sessie is verlopen. Log opnieuw in.")
    return locked


def set_session_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        max_age=settings.session_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=settings.cookie_name,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )


def _normalize_origin(value: str) -> str:
    parts = urlsplit(value.strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def ensure_origin(request: Request) -> None:
    """Require a trusted Origin (or Referer) on state-changing requests."""
    settings = get_settings()
    allowed = {_normalize_origin(origin) for origin in settings.allowed_origins}
    origin = request.headers.get("origin")
    candidate = _normalize_origin(origin) if origin else ""
    if not candidate:
        referer = request.headers.get("referer")
        candidate = _normalize_origin(referer) if referer else ""
    if not candidate or candidate not in allowed:
        raise HTTPException(status_code=403, detail="Ongeldige herkomst van het verzoek.")


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    settings = get_settings()
    token = request.cookies.get(settings.cookie_name)
    if not token:
        raise HTTPException(status_code=401, detail="Log eerst in.")
    session = db.scalar(
        select(UserSession).where(UserSession.token_hash == token_digest(token))
    )
    now = utcnow()
    expires = aware(session.expires_at) if session is not None else None
    if session is None or (expires is not None and expires <= now):
        if session is not None:
            db.delete(session)
            db.commit()
        raise HTTPException(status_code=401, detail="Je sessie is verlopen. Log opnieuw in.")
    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Dit account is niet actief.")
    seen = aware(session.last_seen_at) if session.last_seen_at else None
    if seen is None or now - seen >= SEEN_EVERY:
        session.last_seen_at = now
        db.commit()
    return user
