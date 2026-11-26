"""Save fetched articles: one row per address, grouped into stories, old ones cleaned up."""

import hashlib
from datetime import timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.reading.models import ReadingArticle
from app.reading.text import (
    is_long_read,
    same_story,
    section_from_url,
    title_tokens,
    topics_for,
    url_key,
)

RECENT = timedelta(days=3)
STORY_WINDOW = timedelta(hours=48)
KEEP = timedelta(days=30)
FUTURE = timedelta(hours=1)


class Recent:
    """Titles of the owner's recent articles, to recognise the same story at another source."""

    def __init__(self, db, user_id, now):
        rows = db.execute(
            select(ReadingArticle.story_key, ReadingArticle.title, ReadingArticle.published_at)
            .where(
                ReadingArticle.user_id == user_id,
                ReadingArticle.published_at >= now - RECENT,
            )
            .order_by(ReadingArticle.published_at.desc())
            .limit(3000)
        ).all()
        self.items = [(key, title_tokens(title), aware(at)) for key, title, at in rows]

    def story(self, tokens, published):
        for key, other, at in self.items:
            if abs(at - published) <= STORY_WINDOW and same_story(tokens, other):
                return key
        return None

    def add(self, key, tokens, published):
        self.items.insert(0, (key, tokens, published))


def aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _bound_published(value, now):
    published = aware(value)
    now_utc = aware(now)
    return now_utc if published > now_utc + FUTURE else published


def store_items(db, source, items, now, recent=None):
    """Add new articles of one source; returns how many were new. Commits per batch."""
    recent = recent or Recent(db, source.user_id, now)
    now_utc = aware(now)
    created = 0
    for item in items:
        url = item["url"]
        # Sources without a stable address per story (Teletekst) give their own identity.
        key = item.get("key")
        digest = hashlib.sha256(key.encode()).hexdigest() if key else url_key(url)
        existing = db.scalar(
            select(ReadingArticle).where(
                ReadingArticle.user_id == source.user_id, ReadingArticle.url_hash == digest
            )
        )
        if existing is not None:
            if existing.source_id == source.id:
                # Feeds correct titles and intros; keep the newest text and best position.
                existing.title = item["title"][:500]
                existing.summary = (item.get("summary") or "")[:1200] or existing.summary
                existing.image_url = item.get("image_url") or existing.image_url
                existing.position = min(existing.position, item.get("position", 99))
            elif source.id not in {a.get("source_id") for a in existing.also or []}:
                existing.also = [
                    *(existing.also or []),
                    {"source_id": source.id, "name": source.name},
                ][:12]
            item_published = item.get("published_at")
            if item_published is not None:
                candidate = _bound_published(item_published, now_utc)
                if candidate > aware(existing.published_at):
                    existing.published_at = candidate
            continue
        published = _bound_published(item.get("published_at") or now_utc, now_utc)
        if published < now_utc - KEEP:
            continue
        categories = item.get("categories") or []
        section = source.section or (categories[0] if categories else "") or section_from_url(url)
        tokens = title_tokens(item["title"])
        story = recent.story(tokens, published) or digest
        article = ReadingArticle(
            user_id=source.user_id,
            source_id=source.id,
            source_name=source.name,
            url=url[:2048],
            url_hash=digest,
            title=item["title"][:500],
            summary=(item.get("summary") or "")[:1200],
            author=(item.get("author") or "")[:200],
            section=section[:80],
            image_url=item.get("image_url"),
            topics=topics_for(item["title"], categories),
            also=[],
            position=int(item.get("position", 99)),
            long_read=is_long_read(section, categories, item["title"]),
            story_key=story,
            published_at=published,
            fetched_at=now,
            version=1,
        )
        try:
            with db.begin_nested():
                db.add(article)
                db.flush()
        except IntegrityError:
            continue  # saved at the same moment by another fetch
        recent.add(story, tokens, published)
        created += 1
    return created


def cleanup(db, now):
    """Remove articles older than 30 days; saved articles ("Later lezen") stay."""
    result = db.execute(
        delete(ReadingArticle).where(
            ReadingArticle.saved_at.is_(None),
            ReadingArticle.published_at < now - KEEP,
            ReadingArticle.fetched_at < now - KEEP,
        )
    )
    db.commit()
    return result.rowcount or 0
