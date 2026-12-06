"""Lezen: articles from newspaper feeds and newsletters, ranked per owner.

``ReadingSource`` is one RSS/Atom feed, NOS Teletekst or one newsletter sender in a connected
(read-only IMAP) mailbox. ``ReadingArticle`` keeps metadata and optionally sealed article text.
Articles about the same story share a ``story_key``. ``ReadingProfile`` holds the owner's
own interests, muted topics and the weights Lezen learned from what the owner reads.

Full text (``reading/fulltext.py``): ``ReadingLogin`` keeps the owner's own login for one
publisher (one DPG login serves de Volkskrant and AD), sealed with the key for Lezen,
together with the sealed session cookies. The article text is stored sealed per article in
``body_ciphertext`` (structured blocks, never raw HTML) and leaves with the article.
"""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, new_id, utcnow


class ReadingSource(Base):
    __tablename__ = "reading_sources"
    __table_args__ = (
        UniqueConstraint("user_id", "identity_hash", name="uq_reading_source_identity"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(12))  # feed | newsletter | teletext
    name: Mapped[str] = mapped_column(String(120))
    catalog_key: Mapped[str | None] = mapped_column(String(60))
    feed_url: Mapped[str] = mapped_column(String(2048), default="")
    site_url: Mapped[str] = mapped_column(String(2048), default="")
    # Section label for articles of this source ("Opinie"); empty: from the feed itself.
    section: Mapped[str] = mapped_column(String(80), default="")
    subscribed: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # "Altijd tonen in Voor jou": unread articles stay up to 7 days, right after the lead story.
    always_show: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    mail_account_id: Mapped[str | None] = mapped_column(
        ForeignKey("mail_accounts.id", ondelete="CASCADE"), index=True
    )
    # Newsletter: sender address or @domain; link_domain: the site its article links go to.
    sender: Mapped[str] = mapped_column(String(254), default="")
    link_domain: Mapped[str] = mapped_column(String(253), default="")
    identity_hash: Mapped[str] = mapped_column(String(64))
    etag: Mapped[str | None] = mapped_column(String(500))
    last_modified: Mapped[str | None] = mapped_column(String(500))
    cursor: Mapped[dict] = mapped_column(JSON, default=dict)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_fetch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(24))
    last_count: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReadingArticle(Base):
    """Metadata of one article, plus (optional) the sealed full text and its fetch state."""

    __tablename__ = "reading_articles"
    __table_args__ = (
        UniqueConstraint("user_id", "url_hash", name="uq_reading_article_url"),
        Index("ix_reading_articles_user_published", "user_id", "published_at"),
        Index("ix_reading_articles_user_story", "user_id", "story_key"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str | None] = mapped_column(
        ForeignKey("reading_sources.id", ondelete="SET NULL"), index=True
    )
    source_name: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(String(2048))
    url_hash: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str] = mapped_column(String(1200), default="")
    author: Mapped[str] = mapped_column(String(200), default="")
    section: Mapped[str] = mapped_column(String(80), default="")
    image_url: Mapped[str | None] = mapped_column(String(2048))
    topics: Mapped[list] = mapped_column(JSON, default=list)
    # Other sources that delivered the same address: [{"source_id", "name"}].
    also: Mapped[list] = mapped_column(JSON, default=list)
    position: Mapped[int] = mapped_column(Integer, default=0)
    long_read: Mapped[bool] = mapped_column(Boolean, default=False)
    story_key: Mapped[str] = mapped_column(String(64))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Sealed JSON blocks and the outcome, time and lease of the last fetch attempt.
    body_ciphertext: Mapped[str | None] = mapped_column(Text)
    body_status: Mapped[str | None] = mapped_column(String(16))
    body_error: Mapped[str | None] = mapped_column(String(24))
    body_words: Mapped[int | None] = mapped_column(Integer)
    body_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    body_lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReadingLogin(Base):
    """The owner's own login for one publisher; password and cookies only sealed."""

    __tablename__ = "reading_logins"
    __table_args__ = (UniqueConstraint("user_id", "publisher", name="uq_reading_login_publisher"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    publisher: Mapped[str] = mapped_column(String(20))
    credentials_ciphertext: Mapped[str] = mapped_column(Text)
    session_ciphertext: Mapped[str | None] = mapped_column(Text)
    session_saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # new | ok | failed | challenge
    status: Mapped[str] = mapped_column(String(16), default="new")
    error_code: Mapped[str | None] = mapped_column(String(24))
    failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReadingStorySport(Base):
    """Manual classification shared by all articles of one owner's story."""

    __tablename__ = "reading_story_sport"
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    story_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    sport: Mapped[bool] = mapped_column(Boolean)


class ReadingProfile(Base):
    __tablename__ = "reading_profiles"
    __table_args__ = (UniqueConstraint("user_id", name="uq_reading_profile_owner"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    interests: Mapped[list] = mapped_column(JSON, default=list)
    muted: Mapped[list] = mapped_column(JSON, default=list)
    # Learned weights and explicit feedback, e.g. {"topic:klimaat": 0.8, "less:topic:gaza": -1.5}.
    weights: Mapped[dict] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
