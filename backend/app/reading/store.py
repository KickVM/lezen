"""Save fetched articles: one row per address, grouped into stories, old ones cleaned up."""

import hashlib
from datetime import UTC, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.reading.models import ReadingArticle, ReadingProfile, ReadingStorySport
from app.reading.text import (
    is_long_read,
    section_from_url,
    story_match,
    title_places,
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
        self.items = [
            (key, title_tokens(title), title_places(title), aware(at)) for key, title, at in rows
        ]

    def story(self, tokens, published, places=None):
        """The best matching recent story: most shared words, then the highest overlap, then
        the newest article (the list is newest first). Not simply the first that matches."""
        best, best_score = None, None
        for key, other, other_places, at in self.items:
            if abs(at - published) > STORY_WINDOW:
                continue
            score = story_match(tokens, other, places, other_places)
            if score is not None and (best_score is None or score > best_score):
                best, best_score = key, score
        return best

    def add(self, key, tokens, published, places=None):
        self.items.insert(0, (key, tokens, places or set(), published))


def aware(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _bound_published(value, now):
    published = aware(value)
    now_utc = aware(now)
    return now_utc if published > now_utc + FUTURE else published


def duplicate_url(exc):
    """Whether an IntegrityError is the expected one: this address is already saved."""
    text = str(getattr(exc, "orig", exc)).lower()
    return "uq_reading_article_url" in text or (
        "unique" in text and "reading_articles.url_hash" in text
    )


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
        legacy = item.get("legacy_key")
        if existing is None and legacy and legacy != key:
            existing = db.scalar(
                select(ReadingArticle).where(
                    ReadingArticle.user_id == source.user_id,
                    ReadingArticle.url_hash == hashlib.sha256(legacy.encode()).hexdigest(),
                )
            )
            if existing is not None:
                existing.url_hash = digest  # from now on under the new identity
        if existing is not None:
            if existing.source_id == source.id and item.get("provisional"):
                pass  # a stand-in title (Teletekst page unreachable): keep what is stored
            elif existing.source_id == source.id:
                # Feeds correct titles and intros: keep the newest text, and derive subjects,
                # section and long-read again from it (a corrected title can add a sport
                # label or change the subject). The position is the current place in the feed:
                # a story that was on top this morning is not the main item forever.
                title = item["title"][:500]
                categories = item.get("categories") or []
                if title != existing.title or categories:
                    section = (
                        source.section or (categories[0] if categories else "")
                        or section_from_url(url)
                    )
                    existing.topics = topics_for(title, categories)
                    existing.section = section[:80]
                    existing.long_read = is_long_read(section, categories, title)
                existing.title = title
                existing.summary = (item.get("summary") or "")[:1200] or existing.summary
                existing.author = (item.get("author") or "")[:200] or existing.author
                existing.image_url = item.get("image_url") or existing.image_url
                existing.position = int(item.get("position", 99))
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
        places = title_places(item["title"])
        matched_story = recent.story(tokens, published, places)
        # Joining a story you already read (or hid) keeps it read (or hidden).
        read_at, hidden_at = (
            story_state(db, source.user_id, matched_story) if matched_story else (None, None)
        )
        story = matched_story or digest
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
            read_at=read_at,
            hidden_at=hidden_at,
            version=1,
        )
        try:
            with db.begin_nested():
                db.add(article)
                db.flush()
        except IntegrityError as exc:
            if not duplicate_url(exc):
                raise  # another problem: the round for this source fails visibly
            continue  # saved at the same moment by another fetch
        recent.add(story, tokens, published, places)
        created += 1
    return created


def story_state(db, user_id, story_key):
    """Read and hidden state that a new article inherits from its story.

    A story is read once any of its articles is read, and hidden when all are hidden (as in the
    lists). Without this a story you already read came back as unread in Voor jou as soon as
    another newspaper brought it.
    """
    read_at, hidden_count, total, hidden_at = db.execute(
        select(
            func.max(ReadingArticle.read_at),
            func.count(ReadingArticle.hidden_at),
            func.count(),
            func.max(ReadingArticle.hidden_at),
        ).where(ReadingArticle.user_id == user_id, ReadingArticle.story_key == story_key)
    ).one()
    return read_at, (hidden_at if total and hidden_count == total else None)


def cleanup(db, now):
    """Remove articles older than 30 days; saved articles ("Later lezen") stay.

    Afterwards the per-story choices of stories without any article left go too: sport
    corrections and "Minder van dit verhaal". They can never match again and would otherwise
    pile up and be checked for every story in every ranking.
    """
    result = db.execute(
        delete(ReadingArticle).where(
            ReadingArticle.saved_at.is_(None),
            ReadingArticle.published_at < now - KEEP,
            ReadingArticle.fetched_at < now - KEEP,
        )
    )
    db.commit()
    forget_gone_stories(db)
    return result.rowcount or 0


def forget_gone_stories(db):
    """Drop sport corrections and less:story weights whose story has no article left."""
    remaining = select(ReadingArticle.id).where(
        ReadingArticle.user_id == ReadingStorySport.user_id,
        ReadingArticle.story_key == ReadingStorySport.story_key,
    )
    db.execute(delete(ReadingStorySport).where(~remaining.exists()))
    db.commit()
    prefix = "less:story:"
    for profile_id, user_id, weights in db.execute(
        select(ReadingProfile.id, ReadingProfile.user_id, ReadingProfile.weights)
    ).all():
        keys = {key[len(prefix):] for key in weights or {} if key.startswith(prefix)}
        if not keys:
            continue
        alive = set(db.scalars(
            select(ReadingArticle.story_key).distinct().where(
                ReadingArticle.user_id == user_id, ReadingArticle.story_key.in_(keys)
            )
        ))
        if keys <= alive:
            continue
        # Lock and re-read: a "Minder hiervan" in between must not be lost.
        profile = db.scalar(
            select(ReadingProfile).where(ReadingProfile.id == profile_id)
            .with_for_update().execution_options(populate_existing=True)
        )
        if profile is None:
            continue
        kept = {
            key: value for key, value in (profile.weights or {}).items()
            if not key.startswith(prefix) or key[len(prefix):] in alive
            or key[len(prefix):] not in keys
        }
        if kept != profile.weights:
            profile.weights = kept
            profile.version += 1
        db.commit()
