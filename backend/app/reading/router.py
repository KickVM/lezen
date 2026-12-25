"""Lezen: sources (feeds and newsletters), the ranked article list, actions and interests,
newspaper logins and the reading view with the full text."""

import hashlib
from collections import Counter
from datetime import timedelta
from io import BytesIO
from itertools import islice
from types import SimpleNamespace
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from PIL import Image, UnidentifiedImageError
from pydantic import EmailStr, Field, SecretStr, StrictBool
from sqlalchemy import and_, cast, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.security import current_user, ensure_origin
from app.core.database import aware, get_db, utcnow
from app.core.http import audit, commit, mutations, owned
from app.core.jobs import recorded
from app.core.schemas import InputModel
from app.core.search_query import parse_query, query_clauses, search_note
from app.mail.models import MailAccount
from app.reading import (
    catalog,
    feeds,
    fulltext,
    net,
    newsletters,
    publishers,
    score,
    teletext,
)
from app.reading.extract import (
    has_live_updates,
    image_url,
    image_variant,
    merge_image_variants,
    minutes,
)
from app.reading.models import (
    ReadingArticle,
    ReadingLogin,
    ReadingProfile,
    ReadingSource,
    ReadingStorySport,
)
from app.reading.security import SealError, configured, seal
from app.reading.text import (
    fold,
    is_liveblog,
    is_sport,
    source_topic_names,
    topic_choices,
    url_key,
)
from app.users.models import AuditLog, User

router = APIRouter(prefix="/reading", tags=["reading"])

ERRORS = {
    "address": "Gebruik een webadres dat begint met http:// of https://.",
    "private": "Dit adres verwijst naar een intern of lokaal netwerk; dat haalt Lezen niet op.",
    "denied": "De site geeft geen toegang tot deze feed.",
    "missing": "Deze feed bestaat niet (meer). Controleer het adres.",
    "limited": "De site vraagt even te wachten. Lezen probeert het later opnieuw.",
    "unavailable": "De site is tijdelijk niet bereikbaar.",
    "timeout": "De site reageerde niet op tijd.",
    "large": "Deze feed is te groot om op te halen.",
    "redirects": "Dit adres stuurt te vaak door.",
    "invalid": "Dit is geen leesbare RSS- of Atom-feed.",
    "not_found": "Op deze pagina is geen RSS- of Atom-feed gevonden. Probeer het feedadres zelf.",
    "credentials": (
        "Inloggen bij de gekoppelde mailbox is mislukt. Controleer de IMAP-instellingen."
    ),
    "permission": "De mailserver geeft geen toegang tot deze mailbox.",
    "configuration": "De versleutelingssleutel ontbreekt op de server.",
    "unreadable": "Het opgeslagen mailwachtwoord kan niet worden ontsleuteld.",
    "sender": (
        "De mailserver kan niet zoeken op een afzender met letters met accenten. "
        "Gebruik het domein, zoals @krant.nl."
    ),
    "cursor": "De ophaalpositie was ongeldig en is hersteld.",
    "store": "Opslaan van de nieuwe artikelen is mislukt. Lezen probeert het later opnieuw.",
    "search": "De mailserver weigerde de zoekopdracht. Lezen probeert het later opnieuw.",
    "fetch": "De mailserver gaf de nieuwsbrieven niet vrij. Lezen probeert het later opnieuw.",
}
MAX_SOURCES = 100
IMAGE_MAX_BYTES = 5_000_000
FOR_YOU_WINDOW = timedelta(hours=36)
FOR_YOU_LIMIT = 40
FOR_YOU_PUBLISHER_SHARE = 0.25
FOR_YOU_SPARSE_WINDOW = timedelta(days=4)
FOR_YOU_SPARSE_PER_DAY = 5
# "Altijd tonen": at most 5 such stories, up to 7 days old, outside the 40 and the spread.
FOR_YOU_PRIORITY_WINDOW = timedelta(days=7)
FOR_YOU_PRIORITY_LIMIT = 5
LIST_WINDOW = timedelta(days=30)
MAX_SOURCE_FILTER = 40
TELETEXT_WINDOW = timedelta(hours=24)
TELETEXT_FALLBACK_WINDOW = timedelta(hours=48)
TELETEXT_LIMIT = 15
TELETEXT_FIRST_PAGE = 102
TELETEXT_MIN_IMPORTANT = 5
TELETEXT_MIN_STRICT = 3
TELETEXT_QUIET_LIMIT = 8
REFRESH_PAUSE = timedelta(seconds=20)
LOGIN_PAUSE = timedelta(seconds=30)
CHANGED = "Dit is intussen aangepast. Vernieuw de pagina."
NAME_LIMIT = 120  # ReadingSource.name


def explain(code):
    return ERRORS.get(code, "Ophalen is mislukt.") if code else None


# ---------- Sources ----------


class SourceCreate(InputModel):
    kind: Literal["feed", "newsletter"] = "feed"
    catalog_key: str | None = Field(default=None, max_length=60)
    feed_url: str = Field(default="", max_length=2048)
    name: str = Field(default="", max_length=120)
    section: str = Field(default="", max_length=80)
    subscribed: bool = False
    enabled: bool = True
    mail_account_id: UUID | None = None
    sender: str = Field(default="", max_length=254)
    link_domain: str = Field(default="", max_length=253)


class SourceUpdate(InputModel):
    version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    section: str | None = Field(default=None, max_length=80)
    subscribed: bool | None = None
    enabled: bool | None = None
    always_show: bool | None = None
    link_domain: str | None = Field(default=None, max_length=253)


class Discover(InputModel):
    url: str = Field(min_length=4, max_length=2048)


def identity(kind, value):
    return hashlib.sha256(f"{kind}:{value}".encode()).hexdigest()


def source_output(row, accounts=None):
    account = (accounts or {}).get(row.mail_account_id)
    adapter = source_publisher(row)
    return {
        "id": row.id,
        "version": row.version,
        "kind": row.kind,
        "name": row.name,
        "catalog_key": row.catalog_key,
        "publisher": catalog.publisher_name(row.name, row.catalog_key, url=row.site_url),
        "login_publisher": adapter.key if adapter.paid else None,
        "feed_url": row.feed_url,
        "site_url": row.site_url,
        "section": row.section,
        "subscribed": row.subscribed,
        "enabled": row.enabled,
        "always_show": row.always_show,
        "mail_account_id": row.mail_account_id,
        "account_email": account.email if account else None,
        "sender": row.sender,
        "link_domain": row.link_domain,
        "last_fetch_at": aware(row.last_fetch_at) if row.last_fetch_at else None,
        "last_success_at": aware(row.last_success_at) if row.last_success_at else None,
        "last_error": explain(row.last_error),
        "last_count": row.last_count,
    }


def mail_accounts(db, user_id):
    rows = db.scalars(
        select(MailAccount)
        .where(MailAccount.user_id == user_id)
        .order_by(MailAccount.created_at, MailAccount.id)
    ).all()
    return {row.id: row for row in rows if row.provider == "imap"}


def sources_output(db, user_id):
    rows = db.scalars(
        select(ReadingSource)
        .where(ReadingSource.user_id == user_id)
        .order_by(func.lower(ReadingSource.name), ReadingSource.id)
    ).all()
    accounts = mail_accounts(db, user_id)
    added_keys = {row.catalog_key for row in rows if row.catalog_key}
    added_hashes = {row.identity_hash for row in rows}
    return {
        "sources": [source_output(row, accounts) for row in rows],
        "catalog": [
            {
                **item,
                "added": item["key"] in added_keys
                or identity("feed", url_key(item["feed_url"])) in added_hashes,
            }
            for item in catalog.listing()
        ],
        "accounts": [
            {"id": a.id, "email": a.email, "provider": a.provider, "name": a.name}
            for a in accounts.values()
        ],
        "logins": logins_output(db, user_id),
    }


@router.get("/sources")
def sources(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return sources_output(db, user.id)


def lock_owner(db, user_id):
    db.scalar(select(User).where(User.id == user_id).with_for_update())


def check_room(db, user_id):
    count = db.scalar(select(func.count(ReadingSource.id)).where(ReadingSource.user_id == user_id))
    if count >= MAX_SOURCES:
        raise HTTPException(422, f"Je kunt maximaal {MAX_SOURCES} bronnen toevoegen.")


def check_unique(db, user_id, digest):
    if db.scalar(
        select(ReadingSource.id).where(
            ReadingSource.user_id == user_id, ReadingSource.identity_hash == digest
        )
    ):
        raise HTTPException(409, "Deze bron staat al in je lijst.")


@router.post("/sources", status_code=201, dependencies=mutations)
def create_source(
    body: SourceCreate, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    user_id = user.id
    check_room(db, user_id)
    values = {
        "kind": body.kind,
        "section": body.section.strip(),
        "subscribed": body.subscribed,
        "enabled": body.enabled,
    }
    if body.kind == "newsletter":
        if not body.mail_account_id:
            raise HTTPException(422, "Kies de mailbox waarin de nieuwsbrief binnenkomt.")
        account = owned(db, MailAccount, body.mail_account_id, user_id)
        if account.provider != "imap":
            raise HTTPException(422, "Deze mailbox kan Lezen niet doorzoeken.")
        try:
            sender = newsletters.normalize_sender(body.sender)
            domain = newsletters.normalize_domain(
                body.link_domain or newsletters.default_domain(sender)
            )
        except ValueError:
            raise HTTPException(
                422, "Vul het afzenderadres of @domein van de nieuwsbrief in, zoals @nrc.nl."
            ) from None
        values |= {
            "name": (body.name.strip() or f"Nieuwsbrief {domain}")[:NAME_LIMIT],
            "mail_account_id": account.id,
            "sender": sender,
            "link_domain": domain,
            "site_url": f"https://{domain}",
            "identity_hash": identity("mail", f"{account.id}:{sender}"),
        }
    elif body.catalog_key:
        item = catalog.BY_KEY.get(body.catalog_key)
        if item is None:
            raise HTTPException(422, "Deze krant staat niet in de lijst.")
        values |= {
            "kind": item["kind"],
            "subscribed": body.subscribed
            if "subscribed" in body.model_fields_set
            else item["subscribed"],
            "name": body.name.strip() or item["name"],
            "catalog_key": item["key"],
            "feed_url": item["feed_url"],
            "site_url": item["site_url"],
            "section": body.section.strip() or item["section"],
            "identity_hash": identity("feed", url_key(item["feed_url"])),
        }
    else:
        if not body.feed_url.strip():
            raise HTTPException(422, "Vul het adres van de feed of de website in.")
        db.rollback()  # no locks while the site is contacted
        try:
            found = feeds.discover(body.feed_url)[0]
        except (net.FetchError, feeds.FeedError) as exc:
            raise HTTPException(422, explain(exc.code)) from None
        lock_owner(db, user_id)
        check_room(db, user_id)
        values |= {
            "name": (body.name.strip() or (found["title"] or "").strip() or "Eigen feed")[
                :NAME_LIMIT
            ],
            "feed_url": found["url"],
            "site_url": body.feed_url.strip()[:2048],
            "identity_hash": identity("feed", url_key(found["url"])),
        }
    # Every way of adding takes the owner lock and checks again: two requests at the same time
    # can no longer pass the limit of 100 or both add the same source.
    lock_owner(db, user_id)
    check_room(db, user_id)
    check_unique(db, user_id, values["identity_hash"])
    row = ReadingSource(user_id=user_id, cursor={}, last_count=0, version=1, **values)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Deze bron staat al in je lijst.") from None
    audit(db, user_id, "reading.source_added", row.id)
    commit(db, "Deze bron staat al in je lijst.")
    return source_output(row, mail_accounts(db, user_id))


@router.post("/discover", dependencies=[Depends(ensure_origin)])
def discover(body: Discover, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.rollback()
    try:
        return {"feeds": feeds.discover(body.url)}
    except (net.FetchError, feeds.FeedError) as exc:
        raise HTTPException(422, explain(exc.code)) from None


@router.patch("/sources/{source_id}", dependencies=mutations)
def update_source(
    source_id: UUID,
    body: SourceUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    row = owned(db, ReadingSource, source_id, user.id, lock=True)
    if row.version != body.version:
        raise HTTPException(409, CHANGED)
    if body.name is not None and not body.name.strip():
        raise HTTPException(422, "Geef de bron een naam.")
    if body.name is not None and body.name.strip() != row.name:
        row.name = body.name.strip()
        db.execute(
            update(ReadingArticle)
            .where(ReadingArticle.user_id == user.id, ReadingArticle.source_id == row.id)
            .values(source_name=row.name)
        )
    if body.section is not None:
        row.section = body.section.strip()
    if body.subscribed is not None:
        row.subscribed = body.subscribed
    if body.enabled is not None:
        row.enabled = body.enabled
    if body.always_show is not None:
        row.always_show = body.always_show
    if body.link_domain is not None and row.kind == "newsletter":
        try:
            domain = newsletters.normalize_domain(body.link_domain)
        except ValueError:
            raise HTTPException(422, "Vul een domein in, zoals nrc.nl.") from None
        if domain != row.link_domain:
            # A corrected domain starts over: the site follows it, newsletters that were skipped
            # under the old domain are read again (articles are de-duplicated), the source is due
            # right away, and a running round loses its claim so it cannot restore the old cursor.
            row.link_domain = domain
            row.site_url = f"https://{domain}"
            row.cursor = {}
            row.lease_until = None
            row.last_fetch_at = None
    row.version += 1
    audit(db, user.id, "reading.source_updated", row.id)
    commit(db)
    return source_output(row, mail_accounts(db, user.id))


@router.delete("/sources/{source_id}", status_code=204, dependencies=mutations)
def remove_source(
    source_id: UUID,
    version: int = Query(ge=1),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    row = owned(db, ReadingSource, source_id, user.id, lock=True)
    if row.version != version:
        raise HTTPException(409, CHANGED)
    detach_source(db, user.id, row.id)
    db.flush()  # the promoted articles must have their new source before the delete
    db.execute(
        delete(ReadingArticle).where(
            ReadingArticle.user_id == user.id,
            ReadingArticle.source_id == row.id,
            ReadingArticle.saved_at.is_(None),
        )
    )
    audit(db, user.id, "reading.source_removed", row.id)
    adapter = source_publisher(row)
    db.delete(row)
    db.flush()
    if adapter.paid:
        remaining = db.scalars(select(ReadingSource).where(ReadingSource.user_id == user.id)).all()
        if not any(source_publisher(other).key == adapter.key for other in remaining):
            login = fulltext.login_for(db, user.id, adapter.key, lock=True)
            if login is not None:
                audit(db, user.id, "reading.login_removed", login.id)
                db.delete(login)
    commit(db)


def detach_source(db, user_id, source_id):
    """Before a source goes: keep articles that another source also brought.

    An address that two feeds deliver is one row with a main source and the others in ``also``.
    The first remaining source in ``also`` becomes the main source, so the article (with its
    read state) stays; the removed source disappears from every ``also`` list.
    """
    remaining = {
        row.id: row.name
        for row in db.scalars(
            select(ReadingSource).where(
                ReadingSource.user_id == user_id, ReadingSource.id != source_id
            )
        )
    }
    rows = db.scalars(
        select(ReadingArticle).where(
            ReadingArticle.user_id == user_id, source_matches(db, source_id)
        )
    ).all()
    for article in rows:
        others = [
            other for other in article.also or []
            if other.get("source_id") != source_id and other.get("source_id") in remaining
        ]
        if article.source_id == source_id and others:
            heir = others.pop(0)
            article.source_id = heir["source_id"]
            article.source_name = remaining[heir["source_id"]][:120]
        if others != (article.also or []):
            article.also = others


def source_publisher(row):
    if row.kind in {"newsletter", "teletext"}:
        return publishers.GENERIC
    for adapter in publishers.PUBLISHERS.values():
        if row.catalog_key and row.catalog_key in adapter.catalog:
            return adapter
    return publishers.for_url(row.site_url or row.feed_url or "")


@router.post("/refresh", dependencies=[Depends(ensure_origin)])
def refresh(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.reading import job

    user_id = user.id
    now = utcnow()
    rows = db.scalars(
        select(ReadingSource).where(
            ReadingSource.user_id == user_id, ReadingSource.enabled.is_(True)
        )
    ).all()
    if not rows:
        raise HTTPException(422, "Voeg eerst een krant of nieuwsbrief toe.")
    latest = max((aware(r.last_fetch_at) for r in rows if r.last_fetch_at), default=None)
    if latest and latest > now - REFRESH_PAUSE:
        raise HTTPException(429, "Er is net ververst. Probeer het over een halve minuut.")
    ids = [r.id for r in rows]
    db.rollback()
    with recorded("reading_feeds", "app", user_id) as run:
        summary = run["summary"] = job.refresh(db, ids)
    return {
        "articles": summary["articles"],
        "sources": summary["sources"],
        "failed": len(summary["errors"]),
    }


# ---------- Profile ----------


class ProfileUpdate(InputModel):
    version: int | None = Field(default=None, ge=1)
    interests: list[str] = Field(default_factory=list, max_length=40)
    muted: list[str] = Field(default_factory=list, max_length=40)


class Forget(InputModel):
    version: int = Field(ge=1)
    key: str | None = Field(default=None, max_length=80)
    topic: str | None = Field(default=None, min_length=1, max_length=60)


class UndoLess(InputModel):
    version: int = Field(ge=1)
    key: str = Field(max_length=80, pattern=r"^less:")
    previous: float = Field(ge=-score.WEIGHT_LIMIT, le=0)



class UndoMore(InputModel):
    version: int = Field(ge=1)
    key: str = Field(max_length=80, pattern=r"^topic:.+")
    previous: float = Field(ge=-score.WEIGHT_LIMIT, le=score.WEIGHT_LIMIT)
    current: float = Field(ge=-score.WEIGHT_LIMIT, le=score.WEIGHT_LIMIT)


def account_source_names(db, user_id):
    return set(db.scalars(
        select(ReadingSource.name).where(ReadingSource.user_id == user_id)
    ))

def terms(values):
    result, seen = [], set()
    for value in values:
        value = " ".join(str(value).split())[:60]
        if not value:
            continue
        if fold(value) not in seen:
            seen.add(fold(value))
            result.append(value)
    return result


def profile_output(db, user_id, row):
    blocked = source_topic_names(account_source_names(db, user_id))
    weights = (row.weights if row else None) or {}
    story_keys = [
        key.removeprefix("less:story:") for key in weights if key.startswith("less:story:")
    ]
    titles = dict(
        db.execute(
            select(ReadingArticle.story_key, func.min(ReadingArticle.title))
            .where(ReadingArticle.user_id == user_id, ReadingArticle.story_key.in_(story_keys))
            .group_by(ReadingArticle.story_key)
        ).all()
    ) if story_keys else {}
    learned = []
    for key, weight in sorted(weights.items(), key=lambda kv: abs(kv[1]), reverse=True):
        if key.startswith("less:story:"):
            kind, label = "story", titles.get(key.removeprefix("less:story:"), "Ouder verhaal")
        elif key.startswith(("topic:", "less:topic:")):
            kind, label = "topic", key.removeprefix(score.LESS_PREFIX).removeprefix("topic:")
            if label in blocked:
                continue
        else:
            continue
        learned.append({"key": key, "kind": kind, "label": label, "weight": weight})
    interests = (row.interests or []) if row else []
    muted = (row.muted or []) if row else []
    return {
        "version": row.version if row else None,
        "interests": [term for term in interests if fold(term) not in blocked],
        "muted": [term for term in muted if fold(term) not in blocked],
        "learned": learned,
    }


def profile_for(db, user_id, lock=False):
    statement = select(ReadingProfile).where(ReadingProfile.user_id == user_id)
    row = db.scalar(statement.with_for_update() if lock else statement)
    if row is None and lock:
        # Serialise concurrent creation when there is no profile row to lock yet.
        db.scalar(select(User.id).where(User.id == user_id).with_for_update(key_share=True))
        row = db.scalar(statement.with_for_update())
        if row is None:
            row = ReadingProfile(user_id=user_id, interests=[], muted=[], weights={}, version=1)
            db.add(row)
            db.flush()
    return row


@router.get("/profile")
def profile(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return profile_output(db, user.id, profile_for(db, user.id))


@router.put("/profile", dependencies=mutations)
def save_profile(
    body: ProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    row = profile_for(db, user.id, lock=True)
    if body.version != row.version and not (body.version is None and row.version == 1):
        raise HTTPException(409, CHANGED)
    blocked = source_topic_names(account_source_names(db, user.id))
    row.interests = [term for term in terms(body.interests) if fold(term) not in blocked]
    row.muted = [term for term in terms(body.muted) if fold(term) not in blocked]
    row.version += 1
    row.updated_at = utcnow()
    audit(db, user.id, "reading.profile_updated", row.id)
    commit(db)
    return profile_output(db, user.id, row)


@router.post("/profile/forget", dependencies=mutations)
def forget(body: Forget, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = profile_for(db, user.id, lock=True)
    if row.version != body.version:
        raise HTTPException(409, CHANGED)
    if body.topic:
        key = score.topic_key(body.topic)
        row.interests = [term for term in row.interests or [] if score.topic_key(term) != key]
        row.muted = [term for term in row.muted or [] if score.topic_key(term) != key]
        row.weights = {
            k: v for k, v in (row.weights or {}).items() if k not in {key, f"less:{key}"}
        }
    elif body.key:
        row.weights = {k: v for k, v in (row.weights or {}).items() if k != body.key}
    else:
        row.weights = {}
    row.version += 1
    row.updated_at = utcnow()
    audit(db, user.id, "reading.profile_forgotten", row.id)
    commit(db)
    return profile_output(db, user.id, row)


@router.post("/profile/undo-less", dependencies=mutations)
def undo_less(body: UndoLess, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = profile_for(db, user.id, lock=True)
    weights = dict(row.weights or {})
    if row.version != body.version or weights.get(body.key, 0) >= body.previous:
        raise HTTPException(409, CHANGED)
    return restore_feedback(db, user.id, row, weights, body.key, body.previous, "less")


@router.post("/profile/undo-more", dependencies=mutations)
def undo_more(body: UndoMore, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = profile_for(db, user.id, lock=True)
    weights = dict(row.weights or {})
    if (
        row.version != body.version
        or body.current <= body.previous
        or body.current != score.feedback_weight(body.previous, more=True)
        or weights.get(body.key) != body.current
    ):
        raise HTTPException(409, CHANGED)
    return restore_feedback(db, user.id, row, weights, body.key, body.previous, "more")


def restore_feedback(db, user_id, row, weights, key, previous, direction):
    if previous:
        weights[key] = previous
    else:
        weights.pop(key)
    row.weights = weights
    row.version += 1
    row.updated_at = utcnow()
    audit(db, user_id, f"reading.article_{direction}_undone", row.id)
    commit(db)
    return profile_output(db, user_id, row)


# ---------- Articles ----------


class StateChange(InputModel):
    action: Literal["open", "save", "unsave", "read", "unread", "hide", "unhide"]
    version: int | None = Field(default=None, ge=1)
    opened_article_id: UUID | None = None


class BulkStateChange(InputModel):
    action: Literal["read", "unread"]
    ids: list[UUID] = Field(min_length=1, max_length=100)


class SportChange(InputModel):
    sport: StrictBool | None
    expected: StrictBool | None = None


class Feedback(InputModel):
    target: Literal["story", "topic"]
    topic: str | None = Field(default=None, max_length=60)
    version: int | None = Field(default=None, ge=1)


def article_has_source(article, source_id):
    return article.source_id == source_id or any(
        item.get("source_id") == source_id for item in (article.also or [])
    )


def source_matches(db, source):
    if db.get_bind().dialect.name == "postgresql":
        also_match = and_(
            ReadingArticle.also.is_not(None),
            cast(ReadingArticle.also, JSONB).contains([{"source_id": source}]),
        )
    else:
        also_item = func.json_each(ReadingArticle.also).table_valued("value")
        also_match = and_(
            func.json_type(ReadingArticle.also) == "array",
            exists(
                select(1)
                .select_from(also_item)
                .where(func.json_extract(also_item.c.value, "$.source_id") == source)
            ),
        )
    return or_(ReadingArticle.source_id == source, also_match)


def opens_externally(article):
    """True when the article only opens in the newspaper's own app or browser.

    A browser-only publisher (DPG Media, Financial Times) blocks automatic logins, but a free
    article that Lezen did fetch completely is still read in Lezen.
    """
    if getattr(article, "body_status", None) == "full":
        return False
    return publishers.for_url(getattr(article, "url", "") or "").browser_only


def liveblog_article(article):
    """A liveblog by address, title, section or feed label (see ``text.is_liveblog``)."""
    return is_liveblog(
        url=getattr(article, "url", "") or "",
        title=getattr(article, "title", "") or "",
        section=getattr(article, "section", "") or "",
        labels=getattr(article, "topics", None) or (),
    )


def pick_lead(articles, subscribed, source_ids=None):
    """The article to show for a story; with ``source_ids`` one of those sources wins.

    Without ``source_ids`` an article that is readable in Lezen goes before one that only opens
    in the newspaper's own app, so a story that NOS or FD also brings is read in Lezen. Within
    that rule an ordinary article goes before a liveblog of the same story; the liveblog stays
    reachable as another source.
    """
    wanted = {str(value) for value in (source_ids or [])}
    if wanted:
        own = [a for a in articles if any(article_has_source(a, value) for value in wanted)]
        if own:
            return max(
                own, key=lambda a: (
                    not score.is_teletext_article(a),
                    not liveblog_article(a),
                    aware(a.published_at),
                    a.source_id in wanted,
                ),
            )
    return min(
        articles,
        key=lambda a: (
            opens_externally(a),
            liveblog_article(a),
            not (score.article_sources(a) & subscribed),
            score.is_teletext_article(a),
            a.position,
            aware(a.published_at),
        ),
    )


def group_output(articles, lead, ranking=None, *, source_names=()):
    by_publisher = {}
    for article in [lead] + [a for a in articles if a is not lead]:
        external = opens_externally(article)
        live = liveblog_article(article)
        names = [(score.article_publisher(article), article.source_id)]
        names.extend(
            (catalog.publisher_name(other.get("name") or ""), other.get("source_id"))
            for other in article.also or []
        )
        for name, source_id in names:
            # A publisher's liveblog stays a separate choice next to its ordinary article.
            current = by_publisher.get((name, live))
            if name and (not current or (current["opens_externally"] and not external)):
                by_publisher[(name, live)] = {
                    "article_id": article.id,
                    "source_id": source_id,
                    "name": name,
                    "url": article.url,
                    "opens_externally": external,
                    "liveblog": live,
                }
    sources_list = sorted(
        by_publisher.values(), key=lambda item: (item["opens_externally"], item["liveblog"])
    )
    original = image_url(lead.image_url, lead.url)
    cover = proxy_src(f"/api/reading/articles/{lead.id}/images", "cover", original)
    return {
        "id": lead.id,
        "version": lead.version,
        "story_key": lead.story_key,
        "title": lead.title,
        "summary": lead.summary,
        "url": lead.url,
        "image_url": cover,
        "author": lead.author,
        "section": lead.section,
        "source_id": lead.source_id,
        "source_name": score.article_publisher(lead),
        "published_at": aware(lead.published_at),
        "long_read": lead.long_read,
        "topics": (lead.topics or [])[:6],
        "less_topics": topic_choices(
            lead.title, lead.summary, lead.topics, lead.section,
            blocked=score.blocked_topics(articles, source_names),
        ),
        "opened": any(a.opened_at for a in articles),
        "saved": any(a.saved_at for a in articles),
        "read": any(a.read_at for a in articles),
        "hidden": all(a.hidden_at for a in articles),
        "sources": sources_list,
        "opens_externally": opens_externally(lead),
        "liveblog": liveblog_article(lead),
        "score": ranking["score"] if ranking else None,
        "reasons": ranking["reasons"] if ranking else [],
        "full_text": lead.body_status == "full",
        "reading_minutes": minutes(lead.body_words) if lead.body_words else None,
    }


def subscribed_ids(db, user_id):
    return set(
        db.scalars(
            select(ReadingSource.id).where(
                ReadingSource.user_id == user_id, ReadingSource.subscribed.is_(True)
            )
        )
    )


def sport_source_ids(sources):
    return {
        source.id for source in sources
        if is_sport(section=catalog.BY_KEY.get(source.catalog_key, {}).get("section", ""))
    }


def sport_overrides(db, user_id):
    return dict(db.execute(
        select(ReadingStorySport.story_key, ReadingStorySport.sport)
        .where(ReadingStorySport.user_id == user_id)
    ).tuples().all())


SPORT_FIELDS = ("id", "story_key", "source_id", "also", "section", "url", "topics", "title")


def sport_article(article, sport_sources, overrides):
    manual = overrides.get(article.story_key)
    if manual is not None:
        return manual
    return (
        article.source_id in sport_sources
        or any(item.get("source_id") in sport_sources for item in article.also or [])
        or is_sport(
            section=article.section, url=article.url, topics=article.topics or [],
            title=article.title,
        )
    )


def sparse_sources(db, source_ids, user_id, now):
    """IDs from publishers with fewer than five articles per day over the last four days."""
    if not source_ids:
        return set()
    pairs = db.execute(
        select(ReadingArticle.source_id, ReadingArticle.story_key)
        .where(
            ReadingArticle.user_id == user_id,
            ReadingArticle.source_id.in_(source_ids),
            ReadingArticle.published_at >= now - FOR_YOU_SPARSE_WINDOW,
        )
        .distinct()
    )
    stories = {}
    for source_id, story_key in pairs:
        stories.setdefault(source_ids[source_id], set()).add(story_key)
    threshold = FOR_YOU_SPARSE_PER_DAY * FOR_YOU_SPARSE_WINDOW.days
    return {
        source_id for source_id, publisher in source_ids.items()
        if len(stories.get(publisher, ())) < threshold
    }


def spread_publishers(ranked_stories, subscribed):
    """Reserve one eligible story per subscribed publisher, then fill by score up to the cap."""
    cap = int(FOR_YOU_LIMIT * FOR_YOU_PUBLISHER_SHARE)
    entries = [
        (score.article_publisher(lead), (members, ranking), lead)
        for members, ranking in ranked_stories
        for lead in [pick_lead(members, subscribed)]
    ]
    reserved = {}
    for index, (publisher, _, lead) in enumerate(entries):
        if score.article_sources(lead) & subscribed:
            reserved.setdefault(publisher, index)
    indexes = set(list(reserved.values())[:FOR_YOU_LIMIT])
    counts = Counter(entries[index][0] for index in indexes)
    for index, (publisher, _, _) in enumerate(entries):
        if len(indexes) >= FOR_YOU_LIMIT:
            break
        if index not in indexes and counts[publisher] < cap:
            indexes.add(index)
            counts[publisher] += 1

    pending = [entries[index] for index in sorted(indexes)]
    selection, last = [], None
    while pending:
        # Use the leading score when possible. A majority publisher must go now
        # to keep enough other publishers left for alternating later.
        publisher, remaining = counts.most_common(1)[0]
        needs_majority = remaining == len(pending) - remaining + 1
        if publisher != last and needs_majority:
            index = next(i for i, (name, _, _) in enumerate(pending) if name == publisher)
        else:
            index = next((i for i, (name, _, _) in enumerate(pending) if name != last), 0)
        last, story_ranking, _ = pending.pop(index)
        counts[last] -= 1
        selection.append(story_ranking)
    return selection


def priority_source_ids(sources):
    """Enabled sources the owner wants to see always in Voor jou ("Altijd tonen")."""
    return {source.id for source in sources if source.enabled and source.always_show}


def place_priority(spread, priority_stories):
    """Put up to five "Altijd tonen" stories right after the lead story of Voor jou.

    ``priority_stories`` is [(articles, ranking, newest)], newest first; the lead story keeps
    its place.
    """
    chosen = [(articles, ranking) for articles, ranking, _ in priority_stories]
    return spread[:1] + chosen[:FOR_YOU_PRIORITY_LIMIT] + spread[1:]


def ranked(db, user_id, now, query="", limit_rows=2500, *, source_names=None):
    """Unread stories within the publisher's recommendation window, best first.

    Stories of an "Altijd tonen" source stay up to seven days, come right after the lead story
    (newest first, at most five) and do not count for the limit of 40 or the publisher spread.
    """
    sources = db.scalars(select(ReadingSource).where(ReadingSource.user_id == user_id)).all()
    if source_names is None:
        source_names = {source.name for source in sources}
    publisher_ids = {
        source.id: catalog.publisher_name(source.name, source.catalog_key, url=source.site_url)
        for source in sources if source.enabled
    }
    sparse = sparse_sources(db, publisher_ids, user_id, now)
    priority = priority_source_ids(sources)
    sport_sources = sport_source_ids(sources)
    overrides = sport_overrides(db, user_id)

    def regular(article):
        published = aware(article.published_at)
        return published >= now - FOR_YOU_WINDOW or (
            article.source_id in sparse and published >= now - FOR_YOU_SPARSE_WINDOW
        )

    windows = [
        ReadingArticle.published_at >= now - FOR_YOU_WINDOW,
        and_(
            ReadingArticle.source_id.in_(sparse),
            ReadingArticle.published_at >= now - FOR_YOU_SPARSE_WINDOW,
        ),
    ]
    if priority:
        windows.append(and_(
            or_(*(source_matches(db, value) for value in sorted(priority))),
            ReadingArticle.published_at >= now - FOR_YOU_PRIORITY_WINDOW,
        ))
    filters = [
        ReadingArticle.user_id == user_id,
        ReadingArticle.hidden_at.is_(None),
        ReadingArticle.read_at.is_(None),
        or_(*windows),
    ]

    def candidates(extra_filters=()):
        rows = db.scalars(
            select(ReadingArticle)
            .where(*filters, *extra_filters)
            .order_by(ReadingArticle.published_at.desc(), ReadingArticle.id)
            .execution_options(yield_per=200)
        )
        return grouped(islice(
            (row for row in rows if not sport_article(row, sport_sources, overrides)), limit_rows,
        ))

    def priority_candidates(present, extra_filters=()):
        """Stories of an "Altijd tonen" source that did not fit in the newest rows: a busy day
        on other feeds must not push a still valid priority story out (at most 50 looked at)."""
        if not priority:
            return []
        keys = [
            key for key in db.scalars(
                select(ReadingArticle.story_key)
                .where(
                    *filters, *extra_filters,
                    or_(*(source_matches(db, value) for value in sorted(priority))),
                    ReadingArticle.published_at >= now - FOR_YOU_PRIORITY_WINDOW,
                )
                .group_by(ReadingArticle.story_key)
                .order_by(func.max(ReadingArticle.published_at).desc())
                .limit(50)
            )
            if key not in present
        ]
        if not keys:
            return []
        rows = db.scalars(
            select(ReadingArticle)
            .where(*filters, *extra_filters, ReadingArticle.story_key.in_(keys))
            .order_by(ReadingArticle.published_at.desc(), ReadingArticle.id)
        )
        return grouped(row for row in rows if not sport_article(row, sport_sources, overrides))

    profile_row = profile_for(db, user_id)
    subscribed = {source.id for source in sources if source.subscribed}
    stories = candidates(search_filters(query))
    stories += priority_candidates(
        {articles[0].story_key for articles in stories}, search_filters(query)
    )
    corpus = candidates() if query.strip() else stories
    patterns = score.reading_patterns(
        recommendation_history(db, user_id, now), now,
        common_terms=score.common_terms(corpus, source_names), source_names=source_names,
    )
    weights = (profile_row.weights if profile_row else None) or {}
    result, priority_stories = [], []
    for articles in stories:
        own = [a for a in articles if any(article_has_source(a, value) for value in priority)]
        lead = pick_lead(articles, subscribed, source_ids=priority if own else None)
        ordered = [lead, *(article for article in articles if article is not lead)]
        ranking = score.score_story(
            ordered, profile_row, subscribed, now, patterns=patterns, source_names=source_names,
        )
        if ranking["muted"]:
            continue
        # "Minder hiervan" or "Dit verhaal" ends the priority: the story ranks as usual.
        reduced = own and score.reduction(
            ordered, weights, blocked=score.blocked_topics(ordered, source_names),
        )[0] < 1
        if own and not reduced:
            newest = max(aware(a.published_at) for a in own)
            priority_stories.append((ordered, ranking, newest))
        elif any(regular(article) for article in ordered):
            result.append((ordered, ranking))
    priority_stories.sort(key=lambda item: item[2], reverse=True)
    for ordered, ranking, _ in priority_stories[FOR_YOU_PRIORITY_LIMIT:]:
        if any(regular(article) for article in ordered):
            result.append((ordered, ranking))
    result.sort(key=lambda item: item[1]["score"], reverse=True)
    return place_priority(spread_publishers(result, subscribed), priority_stories), subscribed


def teletext_stories(db, user_id, now, query=""):
    """Stories for Teletekst: [(articles, ranking)], most important first, at most 15.

    The last 24 hours; 48 hours when that gives fewer than five important stories. Read
    stories stay (so page numbers do not shift while reading); hidden and muted ones go. A
    quiet owner (fewer than three important stories in 48 hours) gets the best recent stories.
    """
    profile_row = profile_for(db, user_id)
    subscribed = subscribed_ids(db, user_id)
    source_names = account_source_names(db, user_id)

    def collect(window):
        rows = db.scalars(
            select(ReadingArticle)
            .where(
                ReadingArticle.user_id == user_id,
                ReadingArticle.hidden_at.is_(None),
                ReadingArticle.published_at >= now - window,
                *search_filters(query),
            )
            .order_by(ReadingArticle.published_at.desc(), ReadingArticle.id)
            .limit(2500)
        ).all()
        found = []
        for articles in grouped(rows):
            ranking = score.score_teletext(
                articles, profile_row, subscribed, now, source_names=source_names
            )
            if not ranking["muted"]:
                found.append((articles, ranking))
        found.sort(
            key=lambda item: (
                item[1]["score"],
                max(aware(a.published_at) for a in item[0]),
            ),
            reverse=True,
        )
        return found

    stories = collect(TELETEXT_WINDOW)
    important = [item for item in stories if item[1]["important"]]
    if len(important) < TELETEXT_MIN_IMPORTANT:
        stories = collect(TELETEXT_FALLBACK_WINDOW)
        important = [item for item in stories if item[1]["important"]]
    if len(important) < TELETEXT_MIN_STRICT:
        important = stories[:TELETEXT_QUIET_LIMIT]
    return important[:TELETEXT_LIMIT], subscribed


def grouped(rows):
    groups = {}
    for row in rows:
        groups.setdefault(row.story_key, []).append(row)
    return list(groups.values())


def search_filters(query):
    if not query.strip():
        return []
    return query_clauses(
        parse_query(query),
        text_columns=[
            ReadingArticle.title,
            ReadingArticle.summary,
            ReadingArticle.source_name,
            ReadingArticle.section,
            ReadingArticle.author,
        ],
        datetime_column=ReadingArticle.published_at,
    )


@router.get("/articles")
def articles(
    view: Literal["foryou", "teletext", "latest", "sport", "sources", "saved", "read"] = "foryou",
    source_id: list[UUID] | None = Query(default=None),
    q: str = Query("", max_length=200),
    offset: int = Query(0, ge=0, le=5000),
    limit: int | None = Query(None, ge=1, le=100),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    user_id = user.id
    limit = limit or (FOR_YOU_LIMIT + FOR_YOU_PRIORITY_LIMIT if view == "foryou" else 40)
    now = utcnow()
    source_ids = list(dict.fromkeys(str(value) for value in (source_id or [])))[:MAX_SOURCE_FILTER]
    for value in source_ids:
        owned(db, ReadingSource, value, user_id)
    source_names = account_source_names(db, user_id)
    if view == "foryou":
        stories, subscribed = ranked(db, user_id, now, q, source_names=source_names)
        page = stories[offset : offset + limit]
        items = [
            group_output(story_articles, story_articles[0], ranking, source_names=source_names)
            for story_articles, ranking in page
        ]
        total = len(stories)
    elif view == "teletext":
        stories, subscribed = teletext_stories(db, user_id, now, q)
        total = len(stories)
        items = []
        for number, (story_articles, ranking) in enumerate(stories, TELETEXT_FIRST_PAGE):
            if number - TELETEXT_FIRST_PAGE < offset or len(items) >= limit:
                continue
            lead = pick_lead(story_articles, subscribed)
            item = group_output(story_articles, lead, ranking, source_names=source_names)
            item["page_number"] = number
            item["brief"] = teletext.teletext_brief(story_articles, lead)
            items.append(item)
    else:
        filters = [ReadingArticle.user_id == user_id] + search_filters(q)
        if view == "saved":
            filters.append(ReadingArticle.saved_at.is_not(None))
            order = [ReadingArticle.saved_at.desc()]
        elif view == "read":
            filters.append(ReadingArticle.read_at.is_not(None))
            order = [ReadingArticle.read_at.desc()]
        else:
            # Gelezen artikelen verdwijnen uit Nieuwste en Per krant en staan onder Gelezen.
            filters += [
                ReadingArticle.hidden_at.is_(None),
                ReadingArticle.read_at.is_(None),
                ReadingArticle.published_at >= now - LIST_WINDOW,
            ]
            order = [ReadingArticle.published_at.desc()]
        if source_ids:
            filters.append(or_(*(source_matches(db, value) for value in source_ids)))
        statement = select(ReadingArticle).where(*filters).order_by(*order, ReadingArticle.id)
        if view == "sport":
            sport_sources = sport_source_ids(db.scalars(
                select(ReadingSource).where(ReadingSource.user_id == user_id)
            ))
            overrides = sport_overrides(db, user_id)
            # Recognising sport looks at every unread article of the month: read only the few
            # columns it needs, then load whole articles for the page that is shown.
            marks = db.execute(
                select(*(getattr(ReadingArticle, name) for name in SPORT_FIELDS))
                .where(*filters).order_by(*order, ReadingArticle.id)
                .execution_options(yield_per=1000)
            )
            by_story = {}
            for mark in islice(
                (mark for mark in marks if sport_article(mark, sport_sources, overrides)), 3000
            ):
                by_story.setdefault(mark.story_key, []).append(mark.id)
            total = len(by_story)
            page_keys = list(by_story)[offset : offset + limit]
            ids = [article_id for key in page_keys for article_id in by_story[key]]
            loaded = {
                row.id: row
                for row in db.scalars(select(ReadingArticle).where(ReadingArticle.id.in_(ids)))
            } if ids else {}
            page = [
                [loaded[article_id] for article_id in by_story[key] if article_id in loaded]
                for key in page_keys
            ]
            page = [story_articles for story_articles in page if story_articles]
        else:
            stories = grouped(db.scalars(statement.limit(3000)))
            total = len(stories)
            page = stories[offset : offset + limit]
        keys = [story_articles[0].story_key for story_articles in page]
        members = {}
        if keys:
            statement = select(ReadingArticle).where(
                ReadingArticle.user_id == user_id, ReadingArticle.story_key.in_(keys)
            )
            if view not in {"saved", "read"}:
                statement = statement.where(ReadingArticle.hidden_at.is_(None))
            for row in db.scalars(statement.order_by(ReadingArticle.id)):
                members.setdefault(row.story_key, {})[row.id] = row
        subscribed = subscribed_ids(db, user_id)
        profile_row = profile_for(db, user_id)
        weights = (profile_row.weights or {}) if profile_row else {}
        items = []
        for story_articles in page:
            full = {a.id: a for a in story_articles} | members.get(story_articles[0].story_key, {})
            if source_ids and view not in {"saved", "read"}:
                lead = pick_lead(story_articles, subscribed, source_ids=source_ids)
            else:
                lead = story_articles[0]
            articles_list = list(full.values())
            _, reasons = score.reduction(
                articles_list, weights, blocked=score.blocked_topics(articles_list, source_names),
            )
            items.append(group_output(
                articles_list, lead, {"score": None, "reasons": reasons}, source_names=source_names,
            ))
    counts = db.execute(
        select(
            func.count(ReadingSource.id),
            func.max(ReadingSource.last_success_at),
        ).where(ReadingSource.user_id == user_id)
    ).one()
    return {
        "items": items,
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_sources": bool(counts[0]),
        "updated_at": aware(counts[1]) if counts[1] else None,
        "search_note": search_note(q),
    }


def recommendation_history(db, user_id, now):
    """Recently read, opened or saved stories of the owner (not hidden), most recent interaction
    first: one article per story, at most 60 stories.

    The base of the reading patterns that give "Voor jou" its calm suggestions. The order is by
    the moment of reading, not by publication: an older piece read a minute ago counts, and one
    big story with many newspapers takes one place, not many.
    """
    cutoff = now - score.HISTORY_WINDOW
    marks = db.execute(
        select(
            ReadingArticle.id,
            ReadingArticle.story_key,
            ReadingArticle.read_at,
            ReadingArticle.opened_at,
            ReadingArticle.saved_at,
        ).where(
            ReadingArticle.user_id == user_id,
            ReadingArticle.hidden_at.is_(None),
            or_(
                ReadingArticle.read_at >= cutoff,
                ReadingArticle.opened_at >= cutoff,
                ReadingArticle.saved_at >= cutoff,
            ),
        )
    ).all()
    latest = {}
    for row in marks:
        when = score.interaction_time(row)
        if when is None:
            continue
        best = latest.get(row.story_key)
        if best is None or (when, row.id) > best:
            latest[row.story_key] = (when, row.id)
    chosen = sorted(latest.values(), reverse=True)[: score.HISTORY_LIMIT]
    if not chosen:
        return []
    rows = {
        row.id: row
        for row in db.scalars(
            select(ReadingArticle).where(ReadingArticle.id.in_([id_ for _, id_ in chosen]))
        )
    }
    return [rows[id_] for _, id_ in chosen if id_ in rows]


def story(db, user_id, article):
    """Lock every article of the story in one fixed order (by id) and reload them.

    Callers must not lock a single member first: two devices acting on different articles of the
    same story would then each hold one row and wait for the other's (a deadlock on PostgreSQL).
    """
    return db.scalars(
        select(ReadingArticle)
        .where(ReadingArticle.user_id == user_id, ReadingArticle.story_key == article.story_key)
        .order_by(ReadingArticle.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()


FIELDS = {
    "open": ("opened_at", True),
    "save": ("saved_at", True),
    "unsave": ("saved_at", False),
    "read": ("read_at", True),
    "unread": ("read_at", False),
    "hide": ("hidden_at", True),
    "unhide": ("hidden_at", False),
}


UNDOES = {"unsave": "save", "unread": "read", "unhide": "hide"}


def last_learned(db, user_id, members, action):
    """The article whose single ``action`` (save, read or hide) last changed this story, when
    that is the newest of the action and its undo; None otherwise (undone already, or only by
    a bulk action, which learns nothing)."""
    ids = [member.id for member in members]
    last = db.execute(
        select(AuditLog.action, AuditLog.target_id)
        .where(
            AuditLog.user_id == user_id,
            AuditLog.target_id.in_(ids),
            AuditLog.action.in_([f"reading.article_{action}", f"reading.article_un{action}"]),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1)
    ).first()
    if last is None or last.action != f"reading.article_{action}":
        return None
    return last.target_id


def apply(articles_list, action, now):
    """Set or clear one state on every article of a story; True when anything changed."""
    field, on = FIELDS[action]
    changed = False
    for article in articles_list:
        current = getattr(article, field)
        if on and current is None:
            setattr(article, field, now)
        elif not on and current is not None:
            setattr(article, field, None)
        else:
            continue
        article.version += 1
        changed = True
    return changed


@router.post("/articles/{article_id}/state", dependencies=mutations)
def change_state(
    article_id: UUID,
    body: StateChange,
    background: BackgroundTasks,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    user_id = user.id
    # Read the story key without a lock, then lock all members in a fixed order (see story()).
    article = owned(db, ReadingArticle, article_id, user_id)
    members = story(db, user_id, article)
    article = next((a for a in members if a.id == article.id), None)
    if article is None:  # moved to another story in between
        raise HTTPException(409, CHANGED)
    if body.version is not None and body.version != article.version:
        raise HTTPException(409, CHANGED)
    opened = article
    if body.opened_article_id is not None:
        if body.action != "open":
            raise HTTPException(422, "Kies alleen een krant bij het openen van een artikel.")
        opened = next((a for a in members if a.id == str(body.opened_article_id)), None)
        if opened is None:
            raise HTTPException(404, "Deze krant hoort niet bij dit verhaal.")
    field, on = FIELDS[body.action]
    first_time = on and getattr(article, field) is None
    undone = UNDOES.get(body.action)
    # Undoing a save, read or hide takes back what that action learned, but only when the
    # latest such action on this story was a single one that learned (not "Alles hierboven
    # gelezen", which learns nothing): repeating read/unread no longer strengthens the profile.
    learned_from = (
        last_learned(db, user_id, members, undone)
        if undone is not None and getattr(article, field) is not None else None
    )
    unlearn = learned_from is not None
    changed = apply(members, body.action, utcnow())
    if (first_time and body.action in score.LEARN) or unlearn:
        row = profile_for(db, user_id, lock=True)
        source = opened if not unlearn else next(
            (a for a in members if a.id == learned_from), article
        )
        row.weights = score.learn(
            row.weights, source, undone if unlearn else body.action,
            source_names=account_source_names(db, user_id), undo=unlearn,
        )
        row.updated_at = utcnow()
    if changed and body.action != "open":
        audit(db, user_id, f"reading.article_{body.action}", article.id)
    commit(db)
    if body.action == "save" and configured() and article.body_status != "full":
        background.add_task(fulltext.fetch_background, user_id, article.id)
    return group_output(members, article, source_names=account_source_names(db, user_id))


@router.post("/articles/bulk-state", dependencies=mutations)
def change_states(
    body: BulkStateChange,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Alles hierboven gelezen in een lijst, en Ongedaan maken daarvan.

    Markeert de verhalen van de gegeven artikelen als (on)gelezen. Leert bewust niets: een hele
    lijst wegwerken zegt niets over je interesses. Onbekende of andermans artikelen tellen niet
    mee. `changed` noemt per veranderd verhaal één gegeven artikel, voor Ongedaan maken.
    """
    user_id = user.id
    ids = list(dict.fromkeys(str(item) for item in body.ids))
    # Story keys first without a lock, then every member in one fixed order (as in story()):
    # locking the given rows first could wait crosswise with a single action on the same story.
    rows = db.scalars(
        select(ReadingArticle).where(ReadingArticle.user_id == user_id, ReadingArticle.id.in_(ids))
    ).all()
    keys = sorted({row.story_key for row in rows})
    members = {}
    for member in db.scalars(
        select(ReadingArticle)
        .where(ReadingArticle.user_id == user_id, ReadingArticle.story_key.in_(keys))
        .order_by(ReadingArticle.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ):
        members.setdefault(member.story_key, []).append(member)
    now = utcnow()
    by_id = {row.id: row for row in rows}
    changed = [
        article_id
        for article_id in ids
        if article_id in by_id
        and apply(members.get(by_id[article_id].story_key, []), body.action, now)
    ]
    if changed:
        audit(db, user_id, f"reading.articles_{body.action}_all")
    commit(db)
    return {"changed": changed}


@router.put("/articles/{article_id}/sport", dependencies=mutations)
def change_sport(
    article_id: UUID,
    body: SportChange,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    article = owned(db, ReadingArticle, article_id, user.id)
    # Serialise changes through different sources of the same story, including the first mark.
    lock_owner(db, user.id)
    row = db.get(ReadingStorySport, (user.id, article.story_key))
    previous = row.sport if row is not None else None
    if "expected" in body.model_fields_set and body.expected != previous:
        raise HTTPException(409, CHANGED)
    if body.sport != previous:
        if body.sport is None:
            db.delete(row)
        elif row is None:
            db.add(ReadingStorySport(
                user_id=user.id, story_key=article.story_key, sport=body.sport,
            ))
        else:
            row.sport = body.sport
        audit(db, user.id, "reading.story_sport_changed", article.id)
    commit(db)
    return {"previous": previous}


@router.post("/articles/{article_id}/less", dependencies=mutations)
def less(
    article_id: UUID,
    body: Feedback,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return article_feedback(db, user.id, article_id, body, more=False)


@router.post("/articles/{article_id}/more", dependencies=mutations)
def more(
    article_id: UUID,
    body: Feedback,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if body.target != "topic" or not body.topic:
        raise HTTPException(422, "Kies een onderwerp uit dit artikel.")
    return article_feedback(db, user.id, article_id, body, more=True)


def article_feedback(db, user_id, article_id, body, *, more):
    article = owned(db, ReadingArticle, article_id, user_id, lock=True)
    if body.version is not None and body.version != article.version:
        raise HTTPException(409, CHANGED)
    members = db.scalars(
        select(ReadingArticle).where(
            ReadingArticle.user_id == user_id, ReadingArticle.story_key == article.story_key
        )
    ).all()
    source_names = account_source_names(db, user_id)
    blocked = score.blocked_topics(members, source_names)
    if body.target == "topic":
        choices = topic_choices(
            article.title, article.summary, article.topics, article.section, blocked=blocked,
        )
        topic = body.topic or (choices[0] if choices else None)
        if not topic or fold(topic) not in {fold(choice) for choice in choices}:
            raise HTTPException(422, "Kies een onderwerp uit dit artikel.")
        key = score.topic_key(topic)
    else:
        key = f"story:{article.story_key}"
    if not more:
        key = score.LESS_PREFIX + key
    row = profile_for(db, user_id, lock=True)
    weights = dict(row.weights or {})
    previous = weights.get(key, 0)
    current = score.feedback_weight(previous, more=more)
    undo = None
    if current != previous:
        weights[key] = current
        row.weights = weights
        row.version += 1
        row.updated_at = utcnow()
        undo = {"key": key, "previous": previous, "version": row.version}
        if more:
            undo["current"] = current
        audit(db, user_id, f"reading.article_{'more' if more else 'less'}", article.id)
    commit(db)
    _, reasons = score.reduction(members, weights, blocked=blocked)
    return {
        "article": group_output(
            members, article, {"score": None, "reasons": reasons}, source_names=source_names,
        ),
        "profile": profile_output(db, user_id, row),
        "undo": undo,
    }


@router.get("/summary")
def summary(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Recommended unread stories of the last day, best three by title, plus login alerts."""
    now = utcnow()
    stories, subscribed = ranked(db, user.id, now)
    recent = [
        (story_articles, ranking)
        for story_articles, ranking in stories
        if ranking["reasons"]
        and max(aware(a.published_at) for a in story_articles) >= now - timedelta(hours=24)
    ]
    return {
        "recommended": len(recent),
        "top": [
            {
                "id": lead.id,
                "title": lead.title,
                "source_name": score.article_publisher(lead),
                "url": lead.url,
                "reasons": ranking["reasons"][:1],
            }
            for story_articles, ranking in recent[:3]
            for lead in [pick_lead(story_articles, subscribed)]
        ],
        "alerts": fulltext.failing_login_alerts(db, user.id, now),
    }


# ---------- Reading view and full text ----------


class FetchBody(InputModel):
    force: bool = True
    # Opening a liveblog: fetch again when the stored text is older than LIVEBLOG_REFRESH.
    refresh: bool = False


LIVEBLOG_REFRESH = timedelta(minutes=10)


def stale_liveblog(article, live, now):
    """A liveblog whose stored text may have missed updates by now."""
    fetched = aware(article.body_fetched_at)
    return bool(
        live and article.body_status == "full" and fetched and fetched < now - LIVEBLOG_REFRESH
    )


def can_fetch(adapter, status):
    """Whether 'Volledige tekst ophalen' can still help for this article."""
    if status in {"full", "unsupported"} or adapter.key == "ft":
        return False
    return not (adapter.browser_only and status in {"login", "teaser", "blocked", "challenge"})


def article_detail(db, user_id, article):
    members = db.scalars(
        select(ReadingArticle)
        .where(ReadingArticle.user_id == user_id, ReadingArticle.story_key == article.story_key)
        .order_by(ReadingArticle.id)
    ).all()
    adapter = publishers.for_url(article.url)
    login = fulltext.login_for(db, user_id, adapter.key) if adapter.paid else None
    data = fulltext.body_data(article) if article.body_status == "full" else None
    blocks = data.get("blocks") if data and isinstance(data.get("blocks"), list) else None
    status = article.body_status
    if status == "full" and blocks is None:
        status = "failed"
    words = article.body_words if blocks else None
    primary, images = article_images(article, blocks)
    root = f"/api/reading/articles/{article.id}/images"
    cover, display_blocks = reader_images(root, primary, blocks, images)
    live = liveblog_article(article) or has_live_updates(blocks)
    return {
        **group_output(
            members or [article], article, source_names=account_source_names(db, user_id),
        ),
        "liveblog": live,
        "image_url": cover,
        "body": {
            "status": status,
            "blocks": display_blocks if blocks else None,
            "words": words,
            "minutes": minutes(words) if words else None,
            "reason": fulltext.reason(SimpleNamespace(body_status=status), login, adapter)
            or (fulltext.login_error("configuration") if not blocks and not configured() else None),
            "fetched_at": aware(article.body_fetched_at) if article.body_fetched_at else None,
            "publisher": (
                adapter.short if adapter.key != "generic" else score.article_publisher(article)
            ),
            "can_fetch": can_fetch(adapter, status) and configured(),
            "refresh": stale_liveblog(article, live, utcnow()) and configured(),
            # The text is still there, but the last attempt to update it failed (a liveblog
            # that could not be refreshed): the reader shows how old the text is.
            "stale": bool(blocks) and status == "full" and article.body_error is not None,
            "updated_at": fulltext.body_saved_at(data),
            "configured": configured(),
        },
    }


def article_images(article, blocks):
    primary = image_url(article.image_url, article.url)
    images = {}
    for i, block in enumerate(blocks or []):
        if block["type"] == "img" and (url := image_url(block["src"], article.url)):
            images[i] = url
    return primary, images


def image_version(original):
    """A short fingerprint of the original image address. It is part of the proxy address, so
    a new photo at the same place (a refreshed liveblog) gets a new address and the browser
    never shows the old one from its cache."""
    return hashlib.sha256(original.encode()).hexdigest()[:10]


def proxy_src(root, key, original):
    return f"{root}/{key}?v={image_version(original)}" if original else None


def reader_images(root, primary, blocks, images):
    """Compare original URLs before substituting the owner's image proxy addresses."""
    indexed = []
    for i, block in enumerate(blocks or []):
        if block["type"] != "img":
            indexed.append((i, block))
        elif i in images:
            current = {**block, "src": images[i]}
            if indexed and indexed[-1][1]["type"] == "img":
                previous_index, previous = indexed[-1]
                merged = merge_image_variants(previous, current)
                if merged:
                    index = previous_index if merged["src"] == previous["src"] else i
                    indexed[-1] = (index, merged)
                    continue
            indexed.append((i, current))

    cover = (
        proxy_src(root, "cover", primary) if primary and primary not in images.values() else None
    )
    display = [
        {**block, "src": proxy_src(root, i, block["src"])} if block["type"] == "img" else block
        for i, block in indexed
    ]
    if cover:
        primary_key, primary_width = image_variant(primary)
        # The first set of photos can follow an intro. Keep photos in later sets
        # and individual liveblog updates in their original context.
        start = next(
            (pos for pos, (_, block) in enumerate(indexed) if block["type"] in {"img", "time"}),
            len(indexed),
        )
        for pos in range(start, len(indexed)):
            _, block = indexed[pos]
            if block["type"] != "img":
                break
            key, width = image_variant(block["src"])
            if key == primary_key:
                if width and primary_width > width:
                    display[pos]["src"] = cover
                cover = None
                break
    return cover, display


@router.get("/articles/{article_id}")
def article(article_id: UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = owned(db, ReadingArticle, article_id, user.id)
    return article_detail(db, user.id, row)


# Smaller copies for the list: "thumb" for the small square photo (shorter side 264 px, enough
# for 88 px at 3x), "lead" for the wide photo of the top story (1200 px wide).
IMAGE_SIZES = {"thumb": ("short", 264), "lead": ("width", 1200)}


def resized(pic, size):
    """A WebP copy no larger than the chosen size; None when the original is already small."""
    mode, target = IMAGE_SIZES[size]
    width, height = pic.size
    scale = target / min(width, height) if mode == "short" else target / width
    scale = min(scale, 3 * target / max(width, height)) if mode == "short" else scale
    if scale >= 1:
        return None
    pic.draft("RGB", (max(1, int(width * scale)), max(1, int(height * scale))))
    frame = pic.convert("RGBA" if pic.mode in {"RGBA", "LA", "P"} else "RGB")
    frame = frame.resize(
        (max(1, round(width * scale)), max(1, round(height * scale))), Image.Resampling.LANCZOS
    )
    out = BytesIO()
    frame.save(out, format="WEBP", quality=80, method=4)
    return out.getvalue()


@router.get("/articles/{article_id}/images/{image_id}")
def article_image(
    article_id: UUID,
    image_id: str,
    v: str | None = Query(None, max_length=16),
    size: Literal["thumb", "lead"] | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    try:
        index = int(image_id) if image_id != "cover" else None
    except ValueError:
        raise HTTPException(404, "Deze afbeelding is niet gevonden.") from None
    if index is None:
        # The cover needs only two short columns, not the (sealed) article text.
        found = db.execute(
            select(ReadingArticle.image_url, ReadingArticle.url).where(
                ReadingArticle.id == str(article_id), ReadingArticle.user_id == user.id
            )
        ).first()
        if found is None:
            raise HTTPException(404, "Dit onderdeel is niet gevonden.")
        url = image_url(found.image_url, found.url)
    else:
        row = owned(db, ReadingArticle, article_id, user.id)
        _, images = article_images(row, fulltext.body_of(row))
        url = images.get(index)
    db.rollback()
    if not url or (v is not None and v != image_version(url)):
        # Unknown, or an address of a photo that has since been replaced.
        raise HTTPException(404, "Deze afbeelding is niet gevonden.")
    return image_response(url, size)


def image_response(url, size=None):
    """Download one photo through the safe fetcher and serve it, optionally smaller."""
    try:
        page = net.download(url, accept="image/*", limit=IMAGE_MAX_BYTES, https_only=True)
        with Image.open(
            BytesIO(page.body or b""), formats=["JPEG", "PNG", "WEBP", "AVIF", "GIF"]
        ) as pic:
            if min(pic.size) < 32 or pic.width * pic.height > 32_000_000:
                raise ValueError()
            content_type = Image.MIME[pic.format]
            body = page.body
            smaller = resized(pic, size) if size else None
            if smaller is not None and len(smaller) < len(body):
                body, content_type = smaller, "image/webp"
    except (
        net.FetchError,
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ):
        raise HTTPException(404, "Deze afbeelding is niet beschikbaar.") from None
    return Response(
        body,
        media_type=content_type,
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/articles/{article_id}/fulltext", dependencies=[Depends(ensure_origin)])
def fetch_fulltext(
    article_id: UUID,
    body: FetchBody,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Fetch the full text now ('Volledige tekst ophalen', opening, 'Later lezen')."""
    user_id = user.id
    row = owned(db, ReadingArticle, article_id, user_id)
    if not configured():
        raise HTTPException(503, fulltext.login_error("configuration"))
    force = body.force or (
        body.refresh
        and stale_liveblog(
            row,
            liveblog_article(row) or has_live_updates(fulltext.body_of(row)),
            utcnow(),
        )
    )
    db.rollback()
    fulltext.fetch_now(db, user_id, str(article_id), force=force)
    db.expire_all()
    return article_detail(db, user_id, owned(db, ReadingArticle, article_id, user_id))


# ---------- Newspaper logins ----------


class LoginSave(InputModel):
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=500)
    version: int | None = Field(default=None, ge=1)


def login_output(adapter, row, sources_list):
    if not adapter.paid:
        state, text = "free", "Niet nodig (gratis)"
    elif adapter.browser_only:
        state, text = "external", "Opent in eigen app"
    elif row is None:
        state, text = "none", "Niet ingesteld"
    elif row.status == "ok":
        state, text = "ok", "Ingelogd"
    elif row.status == "challenge":
        state, text = "challenge", "Extra controle nodig"
    elif row.status == "failed":
        state, text = "failed", "Inloggen mislukt"
    else:
        state, text = "new", "Ingesteld"
    return {
        "publisher": adapter.key,
        "name": adapter.name,
        "short": adapter.short,
        "paid": adapter.paid,
        "sources": sources_list,
        "note": adapter.note,
        "browser_only": adapter.browser_only,
        "configured": row is not None,
        "id": row.id if row else None,
        "version": row.version if row else None,
        "state": state,
        "status_text": text,
        "error": fulltext.login_error(row.error_code) if row and row.error_code else None,
        "last_attempt_at": aware(row.last_attempt_at) if row and row.last_attempt_at else None,
        "last_success_at": aware(row.last_success_at) if row and row.last_success_at else None,
        "failing_since": aware(row.failing_since) if row and row.failing_since else None,
    }


def logins_output(db, user_id):
    rows = {
        row.publisher: row
        for row in db.scalars(select(ReadingLogin).where(ReadingLogin.user_id == user_id))
    }
    names = {}
    for source in db.scalars(
        select(ReadingSource)
        .where(ReadingSource.user_id == user_id)
        .order_by(func.lower(ReadingSource.name))
    ):
        names.setdefault(source_publisher(source).key, []).append(source.name)
    items = [
        login_output(adapter, rows.get(adapter.key), names.get(adapter.key, []))
        for adapter in publishers.PUBLISHERS.values()
        if adapter.paid or adapter.key in names
    ]
    return {"configured": configured(), "publishers": items}


def login_adapter(key, *, usable=False):
    """The paid newspaper for a login; ``usable`` refuses one that blocks automatic logins."""
    adapter = publishers.PUBLISHERS.get(key)
    if adapter is None or not adapter.paid:
        raise HTTPException(404, "Voor deze krant is geen login nodig of mogelijk.")
    if usable and adapter.browser_only:
        raise HTTPException(
            409,
            f"{adapter.name} blokkeert automatisch inloggen. Lezen opent artikelen van deze "
            "krant in de eigen app of browser.",
        )
    return adapter


@router.get("/logins")
def logins(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return logins_output(db, user.id)


@router.put("/logins/{publisher}", dependencies=mutations)
def save_login(
    publisher: str,
    body: LoginSave,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Store the owner's own newspaper login, sealed. The password never comes back."""
    adapter = login_adapter(publisher, usable=True)
    if not configured():
        raise HTTPException(503, fulltext.login_error("configuration"))
    user_id = user.id
    row = fulltext.login_for(db, user_id, adapter.key, lock=True)
    if body.version != (row.version if row else None):
        raise HTTPException(409, CHANGED)
    now = utcnow()
    if row is None:
        row = ReadingLogin(
            user_id=user_id, publisher=adapter.key, credentials_ciphertext="", version=1
        )
        db.add(row)
        try:
            db.flush()  # a first login saved at the same moment elsewhere: a clear 409
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, CHANGED) from None
    else:
        row.version += 1
    try:
        row.credentials_ciphertext = seal(
            {"email": body.email, "password": body.password.get_secret_value()},
            user_id,
            fulltext.credentials_context(row),
        )
    except SealError:
        db.rollback()
        raise HTTPException(503, fulltext.login_error("configuration")) from None
    row.session_ciphertext = None
    row.session_saved_at = None
    row.last_attempt_at = row.last_success_at = row.lease_until = None
    row.status, row.error_code, row.failing_since = "new", None, None
    row.updated_at = now
    audit(db, user_id, "reading.login_saved", row.id)
    commit(db, "Deze login is intussen ook opgeslagen. Vernieuw de pagina.")
    return login_output(adapter, row, [])


@router.post("/logins/{publisher}/test", dependencies=[Depends(ensure_origin)])
def check_login(publisher: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """'Inloggen testen': log in at the newspaper now and keep the session (sealed)."""
    adapter = login_adapter(publisher, usable=True)
    user_id = user.id
    row = fulltext.login_for(db, user_id, adapter.key)
    if row is None:
        raise HTTPException(404, "Stel eerst een login in voor deze krant.")
    login_id = row.id
    db.rollback()
    code = fulltext.test_login(db, user_id, adapter.key, LOGIN_PAUSE)
    if code == "pause":
        raise HTTPException(429, "Er is net ingelogd. Probeer het over een halve minuut.")
    if code == "busy":
        raise HTTPException(409, "Lezen is al bezig met inloggen bij deze krant.")
    if code is None or code == "changed_during_test":
        raise HTTPException(409, CHANGED)
    db.expire_all()
    audit(db, user_id, "reading.login_tested", login_id)
    commit(db)
    return login_output(adapter, fulltext.login_for(db, user_id, adapter.key), [])


@router.delete("/logins/{publisher}", status_code=204, dependencies=mutations)
def remove_login(
    publisher: str,
    version: int = Query(ge=1),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Forget the login and the session cookies of this newspaper."""
    adapter = login_adapter(publisher)
    row = fulltext.login_for(db, user.id, adapter.key, lock=True)
    if row is None:
        raise HTTPException(404, "Dit onderdeel is niet gevonden.")
    if row.version != version:
        raise HTTPException(409, CHANGED)
    audit(db, user.id, "reading.login_removed", row.id)
    db.delete(row)
    commit(db)
