"""Argon2id passwords, HttpOnly session cookies and Origin enforcement."""

import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select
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


def create_session(db: Session, user: User) -> str:
    settings = get_settings()
    token = secrets.token_urlsafe(32)
    now = utcnow()
    session = UserSession(
        user_id=user.id,
        token_hash=token_digest(token),
        expires_at=now + timedelta(days=settings.session_days),
        created_at=now,
        last_seen_at=now,
    )
    db.add(session)
    return token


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
    return user
