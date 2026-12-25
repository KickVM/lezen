"""Homescreen widget: manage read-only tokens (session) and read the top of Voor jou (token).

A widget token is a random 32-byte value with the prefix ``lzw_``. Only its SHA-256 hash is
stored; the token itself is shown once. The token works only for ``GET /api/widget/voor-jou``
and the cover photos it lists (``GET /api/widget/voor-jou/{id}/foto``): every other endpoint
keeps requiring the session cookie, and the widget endpoints ignore cookies.
The token is only accepted in the ``Authorization`` header (never in the address), so it does
not end up in access logs.
"""

import hashlib
import secrets
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.security import current_user, lock_session_user
from app.core.database import aware, get_db, utcnow
from app.core.http import audit, mutations, owned
from app.core.rate_limit import limit_widget
from app.core.schemas import InputModel
from app.reading.extract import image_url
from app.reading.models import ReadingArticle
from app.reading.router import (
    account_source_names,
    group_output,
    image_response,
    image_version,
    ranked,
)
from app.users.models import User
from app.widget.models import WidgetToken

router = APIRouter(prefix="/widget", tags=["widget"])

TOKEN_PREFIX = "lzw_"
MAX_TOKENS = 5
DEFAULT_ITEMS = 5
MAX_ITEMS = 10
LAST_USED_STEP = timedelta(minutes=5)
INVALID = "Deze widgetcode is ongeldig of ingetrokken. Maak een nieuwe in Instellingen."
NO_STORE = {"Cache-Control": "no-store"}


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def article_path(article_id: str) -> str:
    """Deep link that opens the article in the reader of Lezen."""
    return f"/?artikel={article_id}"


def photo_path(article_id: str, original: str | None) -> str | None:
    """Address of the cover photo for the widget; None when the article has no photo."""
    if not original:
        return None
    return f"/api/widget/voor-jou/{article_id}/foto?v={image_version(original)}"


def unauthorized(detail: str = INVALID) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def widget_user(request: Request, db: Session = Depends(get_db)) -> User:
    """The owner of a valid widget token from ``Authorization: Bearer``; cookies are ignored."""
    limit_widget(request)
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    token = value.strip()
    if scheme.lower() != "bearer" or not token:
        raise unauthorized("Geef de widgetcode mee.")
    if not token.startswith(TOKEN_PREFIX) or len(token) > 100:
        raise unauthorized()
    row = db.scalar(select(WidgetToken).where(WidgetToken.token_hash == token_hash(token)))
    if row is None:
        raise unauthorized()
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        raise unauthorized()
    now = utcnow()
    last = aware(row.last_used_at)
    if last is None or now - last >= LAST_USED_STEP:
        row.last_used_at = now
        db.commit()
    return user


class TokenCreate(InputModel):
    name: str = Field(default="iPhone", max_length=60)


def token_output(row: WidgetToken) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "created_at": aware(row.created_at),
        "last_used_at": aware(row.last_used_at),
    }


@router.get("/tokens")
def tokens(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(WidgetToken)
        .where(WidgetToken.user_id == user.id)
        .order_by(WidgetToken.created_at, WidgetToken.id)
    ).all()
    return {"tokens": [token_output(row) for row in rows], "max_tokens": MAX_TOKENS}


@router.post("/tokens", status_code=201, dependencies=mutations)
def create_token(
    body: TokenCreate,
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    # Lock the owner row so two simultaneous requests cannot pass the limit together, and so a
    # password change or reset that just ended this session cannot be followed by a new code.
    user = lock_session_user(request, db, user)
    count = db.scalar(select(func.count(WidgetToken.id)).where(WidgetToken.user_id == user.id))
    if count >= MAX_TOKENS:
        raise HTTPException(
            status_code=409,
            detail=f"Je hebt al {MAX_TOKENS} widgetcodes. Trek er eerst een in.",
        )
    token = new_token()
    row = WidgetToken(
        user_id=user.id,
        name=" ".join(body.name.split())[:60] or "iPhone",
        token_hash=token_hash(token),
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    audit(db, user.id, "widget.token_created", row.id)
    db.commit()
    response.headers.update(NO_STORE)
    return {"token": token, "item": token_output(row)}


@router.delete("/tokens/{token_id}", status_code=204, dependencies=mutations)
def revoke_token(token_id: UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = owned(db, WidgetToken, token_id, user.id)
    db.delete(row)
    audit(db, user.id, "widget.token_revoked", row.id)
    db.commit()
    return Response(status_code=204)


@router.get("/voor-jou")
def for_you(
    response: Response,
    limit: int = Query(DEFAULT_ITEMS, ge=1, le=MAX_ITEMS),
    user: User = Depends(widget_user),
    db: Session = Depends(get_db),
):
    """The top unread stories of Voor jou, in the same order as the app (sport excluded)."""
    now = utcnow()
    source_names = account_source_names(db, user.id)
    stories, _ = ranked(db, user.id, now, source_names=source_names)
    items = []
    for story_articles, ranking in stories[:limit]:
        lead = story_articles[0]
        item = group_output(story_articles, lead, ranking, source_names=source_names)
        others = {source["name"] for source in item["sources"]} - {item["source_name"]}
        original = image_url(lead.image_url, lead.url)
        items.append({
            "id": lead.id,
            "title": item["title"],
            "source": item["source_name"],
            "published_at": item["published_at"],
            "liveblog": item["liveblog"],
            "others": len(others),
            "path": article_path(lead.id),
            "image_url": photo_path(lead.id, original),
        })
    db.rollback()
    response.headers.update(NO_STORE)
    return {"items": items, "generated_at": now}


@router.get("/voor-jou/{article_id}/foto")
def cover_photo(
    article_id: UUID,
    v: str | None = Query(None, max_length=16),
    user: User = Depends(widget_user),
    db: Session = Depends(get_db),
):
    """The cover photo of one of the owner's articles, resized for the widget (token only)."""
    found = db.execute(
        select(ReadingArticle.image_url, ReadingArticle.url).where(
            ReadingArticle.id == str(article_id), ReadingArticle.user_id == user.id
        )
    ).first()
    db.rollback()
    original = image_url(found.image_url, found.url) if found else None
    if not original or (v is not None and v != image_version(original)):
        raise HTTPException(404, "Deze afbeelding is niet gevonden.")
    return image_response(original, "lead")
