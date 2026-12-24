"""Privacy export for an owner: never exposes passwords, cookies or sealed ciphertext."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import aware, utcnow
from app.mail.models import MailAccount
from app.reading.models import (
    ReadingArticle,
    ReadingLogin,
    ReadingProfile,
    ReadingSource,
    ReadingStorySport,
)
from app.users.models import User, UserSession
from app.widget.models import WidgetToken

ARTICLE_FIELDS = (
    "id", "story_key", "source_id", "source_name", "url", "title", "summary", "author",
    "section", "topics", "published_at", "opened_at", "saved_at", "read_at", "hidden_at",
    "body_status",
)


def privacy_export(db: Session, user_id: str) -> dict:
    user = db.get(User, user_id)
    sources = db.scalars(
        select(ReadingSource)
        .where(ReadingSource.user_id == user_id)
        .order_by(ReadingSource.created_at, ReadingSource.id)
    ).all()
    profiles = db.scalars(
        select(ReadingProfile).where(ReadingProfile.user_id == user_id)
    ).all()
    sport_marks = db.scalars(
        select(ReadingStorySport)
        .where(ReadingStorySport.user_id == user_id)
        .order_by(ReadingStorySport.story_key)
    ).all()
    logins = db.scalars(
        select(ReadingLogin)
        .where(ReadingLogin.user_id == user_id)
        .order_by(ReadingLogin.publisher)
    ).all()
    mail_accounts = db.scalars(
        select(MailAccount)
        .where(MailAccount.user_id == user_id)
        .order_by(MailAccount.created_at, MailAccount.id)
    ).all()

    widget_tokens = db.scalars(
        select(WidgetToken)
        .where(WidgetToken.user_id == user_id)
        .order_by(WidgetToken.created_at, WidgetToken.id)
    ).all()

    sessions = db.scalars(
        select(UserSession)
        .where(UserSession.user_id == user_id)
        .order_by(UserSession.created_at, UserSession.id)
    ).all()

    # Only the exported columns, read in batches: never the sealed article text, which can be
    # many megabytes per archive and is not part of the export anyway.
    articles = db.execute(
        select(*(getattr(ReadingArticle, name) for name in ARTICLE_FIELDS))
        .where(ReadingArticle.user_id == user_id)
        .order_by(ReadingArticle.published_at.desc(), ReadingArticle.id)
        .execution_options(yield_per=2000)
    )

    return {
        "exported_at": utcnow().isoformat(),
        "user": (
            {
                "id": user.id,
                "email": user.email,
                "name": user.name,
                "created_at": aware(user.created_at).isoformat() if user.created_at else None,
            }
            if user
            else None
        ),
        "mail_accounts": [
            {
                "id": account.id,
                "name": account.name,
                "email": account.email,
                "provider": account.provider,
                "imap_host": account.imap_host,
                "imap_port": account.imap_port,
                "folder": account.folder,
                "use_ssl": account.use_ssl,
                "status": account.status,
            }
            for account in mail_accounts
        ],
        "reading_sources": [
            {
                "id": row.id,
                "kind": row.kind,
                "name": row.name,
                "catalog_key": row.catalog_key,
                "feed_url": row.feed_url,
                "site_url": row.site_url,
                "section": row.section,
                "subscribed": row.subscribed,
                "enabled": row.enabled,
                "always_show": row.always_show,
                "sender": row.sender,
                "link_domain": row.link_domain,
                "created_at": aware(row.created_at).isoformat() if row.created_at else None,
            }
            for row in sources
        ],
        "reading_profiles": [
            {
                "id": row.id,
                "interests": list(row.interests or []),
                "muted": list(row.muted or []),
                "weights": dict(row.weights or {}),
                "updated_at": aware(row.updated_at).isoformat() if row.updated_at else None,
            }
            for row in profiles
        ],
        "reading_articles": [
            {
                "id": row.id,
                "story_key": row.story_key,
                "source_id": row.source_id,
                "source_name": row.source_name,
                "url": row.url,
                "title": row.title,
                "summary": row.summary,
                "author": row.author,
                "section": row.section,
                "topics": list(row.topics or []),
                "published_at": aware(row.published_at).isoformat() if row.published_at else None,
                "opened_at": aware(row.opened_at).isoformat() if row.opened_at else None,
                "saved_at": aware(row.saved_at).isoformat() if row.saved_at else None,
                "read_at": aware(row.read_at).isoformat() if row.read_at else None,
                "hidden_at": aware(row.hidden_at).isoformat() if row.hidden_at else None,
                "body_status": row.body_status,
            }
            for row in articles
        ],
        "reading_story_sport": [
            {"story_key": row.story_key, "sport": row.sport}
            for row in sport_marks
        ],
        "reading_logins": [
            {"publisher": row.publisher, "configured": True}
            for row in logins
        ],
        # Only metadata: the token and its hash never leave the server.
        "widget_tokens": [
            {
                "id": row.id,
                "name": row.name,
                "created_at": aware(row.created_at).isoformat() if row.created_at else None,
                "last_used_at": (
                    aware(row.last_used_at).isoformat() if row.last_used_at else None
                ),
            }
            for row in widget_tokens
        ],
        # Ingelogde apparaten: coarse label and times only, never the session token or hash.
        "sessions": [
            {
                "device": row.device,
                "method": row.method,
                "created_at": aware(row.created_at).isoformat() if row.created_at else None,
                "last_seen_at": aware(row.last_seen_at).isoformat() if row.last_seen_at else None,
                "expires_at": aware(row.expires_at).isoformat() if row.expires_at else None,
            }
            for row in sessions
        ],
    }
