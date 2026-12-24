"""Authentication routes: login, logout, current user, password change, privacy export."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field, SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth.security import (
    DUMMY_HASH,
    clear_session_cookie,
    create_session,
    current_user,
    ensure_origin,
    hasher,
    lock_session_user,
    lock_user,
    set_session_cookie,
    token_digest,
    verify_password,
)
from app.core.config import get_settings
from app.core.database import aware, get_db, utcnow
from app.core.http import audit, mutations
from app.core.rate_limit import limit_login
from app.core.schemas import InputModel
from app.users.models import User, UserSession
from app.users.privacy import privacy_export
from app.widget.models import revoke_widget_tokens

router = APIRouter(prefix="/auth", tags=["auth"])
LOGIN_ERROR = "E-mailadres, gebruikersnaam of wachtwoord klopt niet."


class LoginRequest(InputModel):
    email: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=500)


class PasswordChangeRequest(InputModel):
    current_password: SecretStr = Field(min_length=1, max_length=500)
    new_password: SecretStr = Field(min_length=10, max_length=500)


def user_output(user: User) -> dict:
    return {"id": user.id, "email": user.email, "name": user.name}


@router.post("/login", dependencies=[Depends(ensure_origin)])
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    identifier = body.email.strip().lower()
    if not identifier:
        raise HTTPException(status_code=401, detail=LOGIN_ERROR)
    email = get_settings().login_aliases.get(identifier, identifier)
    limit_login(request, email)
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    if user is None or not user.is_active:
        # Same work as a wrong password: the response time does not reveal which accounts exist.
        verify_password(DUMMY_HASH, body.password.get_secret_value())
        raise HTTPException(status_code=401, detail=LOGIN_ERROR)
    checked_hash = user.password_hash
    if not verify_password(checked_hash, body.password.get_secret_value()):
        raise HTTPException(status_code=401, detail=LOGIN_ERROR)
    # A password change or reset may have committed while the (slow) check ran: only store a
    # session if the account still has the password that was just verified.
    user = lock_user(db, user.id)
    if user is None or not user.is_active or user.password_hash != checked_hash:
        raise HTTPException(status_code=401, detail=LOGIN_ERROR)
    if hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hasher.hash(body.password.get_secret_value())
        user.updated_at = utcnow()
    token = create_session(db, user, request)
    audit(db, user.id, "auth.login")
    db.commit()
    set_session_cookie(response, token)
    return user_output(user)


@router.post("/logout", status_code=204, dependencies=[Depends(ensure_origin)])
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    settings = get_settings()
    token = request.cookies.get(settings.cookie_name)
    if token:
        db.execute(delete(UserSession).where(UserSession.token_hash == token_digest(token)))
        db.commit()
    clear_session_cookie(response)
    return Response(status_code=204, headers=response.headers)


@router.get("/me")
def me(user: User = Depends(current_user)):
    return user_output(user)


@router.post("/password", status_code=204, dependencies=mutations)
def change_password(
    body: PasswordChangeRequest,
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    user = lock_session_user(request, db, user)
    if not verify_password(user.password_hash, body.current_password.get_secret_value()):
        raise HTTPException(status_code=400, detail="Je huidige wachtwoord klopt niet.")
    user.password_hash = hasher.hash(body.new_password.get_secret_value())
    user.updated_at = utcnow()
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    # A new password also ends the widget codes: they may have been shared with the old one.
    if revoke_widget_tokens(db, user.id):
        audit(db, user.id, "widget.tokens_revoked")
    token = create_session(db, user, request)
    audit(db, user.id, "auth.password_changed")
    db.commit()
    set_session_cookie(response, token)
    return Response(status_code=204, headers=response.headers)


@router.get("/export")
def export_data(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return privacy_export(db, user.id)


def _session_token_hash(request: Request) -> str:
    return token_digest(request.cookies.get(get_settings().cookie_name) or "")


def _when(value):
    return aware(value).isoformat() if value else None


@router.get("/sessions")
def list_sessions(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Ingelogde apparaten: this device first, then the most recently active."""
    own = _session_token_hash(request)
    now = utcnow()
    rows = db.scalars(
        select(UserSession).where(UserSession.user_id == user.id, UserSession.expires_at > now)
    ).all()
    items = [
        {
            "id": row.id,
            "device": row.device,
            "method": row.method,
            "created_at": _when(row.created_at),
            "last_seen_at": _when(row.last_seen_at),
            "current": row.token_hash == own,
        }
        for row in rows
    ]
    current = [item for item in items if item["current"]]
    others = sorted(
        (item for item in items if not item["current"]),
        key=lambda item: item["last_seen_at"] or "", reverse=True,
    )
    return {"items": current + others}


@router.delete("/sessions/{session_id}", status_code=204, dependencies=mutations)
def end_session(
    session_id: UUID,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Log one other device out. This device logs out with Uitloggen."""
    # A password change elsewhere may have ended this session after current_user passed.
    user = lock_session_user(request, db, user)
    row = db.scalar(
        select(UserSession).where(
            UserSession.id == str(session_id), UserSession.user_id == user.id
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Dit apparaat is al uitgelogd.")
    if row.token_hash == _session_token_hash(request):
        raise HTTPException(status_code=400, detail="Gebruik Uitloggen voor dit apparaat.")
    db.delete(row)
    audit(db, user.id, "auth.session_ended")
    db.commit()
    return Response(status_code=204)


@router.post("/sessions/end-others", dependencies=mutations)
def end_other_sessions(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Log every other device out; this one stays logged in. Widget codes are not touched."""
    # Checked again under the account lock: if a password change ended this session meanwhile,
    # the new session of that change must not be deleted here.
    user = lock_session_user(request, db, user)
    result = db.execute(
        delete(UserSession).where(
            UserSession.user_id == user.id,
            UserSession.token_hash != _session_token_hash(request),
        )
    )
    ended = result.rowcount or 0
    if ended:
        audit(db, user.id, "auth.other_sessions_ended")
    db.commit()
    return {"ended": ended}
