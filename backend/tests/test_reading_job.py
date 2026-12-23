"""Background fetch rounds: a round only saves while it still holds its own claim (Codex B03).

Only made-up feeds and articles.
"""

from datetime import timedelta
from email.utils import format_datetime

from sqlalchemy import func, select

from app.core.database import SessionLocal, utcnow
from app.reading import job, net
from app.reading.models import ReadingArticle, ReadingSource

OWNER = "test-owner"
FEED = "https://krant.example.nl/rss"


def make_source(**extra) -> str:
    with SessionLocal() as db:
        row = ReadingSource(
            user_id=OWNER,
            kind="feed",
            name="Krant Voorbeeld",
            feed_url=FEED,
            identity_hash="hash-krant-voorbeeld",
            **extra,
        )
        db.add(row)
        db.commit()
        return row.id


def page(etag: str, title: str):
    published = format_datetime(utcnow() - timedelta(hours=1))
    body = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Krant Voorbeeld</title>
<item><title>{title}</title><link>https://krant.example.nl/{etag}</link>
<description>Een korte intro.</description><pubDate>{published}</pubDate></item>
</channel></rss>"""
    return lambda url, **_: net.Page(url, body.encode(), "application/rss+xml", etag, None)


def expire_lease(source_id: str) -> None:
    with SessionLocal() as db:
        row = db.get(ReadingSource, source_id)
        row.lease_until = utcnow() - timedelta(seconds=1)
        db.commit()


def state(source_id: str):
    with SessionLocal() as db:
        row = db.get(ReadingSource, source_id)
        count = db.scalar(select(func.count(ReadingArticle.id)))
        return row.etag, row.lease_until, count


def run_round(db, source_id, download):
    claimed = job.claim(db, source_id, utcnow())
    assert claimed is not None
    return claimed, job.gather(claimed, download)


def test_slow_old_round_does_not_overwrite_newer_round():
    source_id = make_source()
    with SessionLocal() as db:
        old, old_result = run_round(db, source_id, page("oud", "Brug bij Voorbeeld weer open"))
        # The old round takes longer than its lease; a new round claims the source.
        expire_lease(source_id)
        new, new_result = run_round(db, source_id, page("nieuw", "Nieuwe brug bij Voorbeeld"))
        assert new.lease != old.lease

        assert job.save(db, new, new_result, utcnow(), {})[0] == 1
        # The old round finishes last: it may not touch the ETag or the (released) lease.
        assert job.save(db, old, old_result, utcnow(), {}) == (0, None)
    etag, lease, count = state(source_id)
    assert etag == "nieuw" and lease is None and count == 1


def test_old_round_finishing_first_leaves_the_newer_lease_alone():
    source_id = make_source()
    with SessionLocal() as db:
        old, old_result = run_round(db, source_id, page("oud", "Brug bij Voorbeeld weer open"))
        expire_lease(source_id)
        new, new_result = run_round(db, source_id, page("nieuw", "Nieuwe brug bij Voorbeeld"))

        assert job.save(db, old, old_result, utcnow(), {}) == (0, None)
        etag, lease, count = state(source_id)
        assert lease is not None and count == 0  # the new round still holds the source

        assert job.save(db, new, new_result, utcnow(), {})[0] == 1
    etag, lease, count = state(source_id)
    assert etag == "nieuw" and lease is None and count == 1


def test_source_paused_during_fetch_keeps_nothing_and_releases_lease():
    source_id = make_source()
    with SessionLocal() as db:
        claimed, result = run_round(db, source_id, page("oud", "Brug bij Voorbeeld weer open"))
        with SessionLocal() as other:
            other.get(ReadingSource, source_id).enabled = False
            other.commit()
        assert job.save(db, claimed, result, utcnow(), {}) == (0, None)
    etag, lease, count = state(source_id)
    assert etag is None and lease is None and count == 0


def test_normal_round_still_saves():
    source_id = make_source()
    with SessionLocal() as db:
        summary = job.refresh(db, [source_id], download=page("v1", "Brug bij Voorbeeld weer open"))
    assert summary == {"sources": 1, "articles": 1, "errors": []}
    etag, lease, count = state(source_id)
    assert etag == "v1" and lease is None and count == 1


def test_corrected_newsletter_domain_starts_over_and_running_round_loses_claim(client, login):
    """N08: new domain and site, empty cursor, due now; a running round cannot restore the old."""
    with SessionLocal() as db:
        row = ReadingSource(
            user_id=OWNER,
            kind="newsletter",
            name="Ochtendbrief Voorbeeld",
            sender="@krant.example.nl",
            link_domain="verkeerd.example.nl",
            site_url="https://verkeerd.example.nl",
            identity_hash="hash-ochtendbrief",
            cursor={"seen": ["oud-bericht"]},
            last_fetch_at=utcnow(),
            lease_until=utcnow() + timedelta(minutes=5),
        )
        db.add(row)
        db.commit()
        source_id, lease = row.id, row.lease_until
    running = job.SimpleNamespace(id=source_id, lease=lease)

    login()
    changed = client.patch(
        f"/api/reading/sources/{source_id}",
        json={"version": 1, "link_domain": "krant.example.nl"},
        headers={"Origin": "http://localhost:3000"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["site_url"] == "https://krant.example.nl"
    with SessionLocal() as db:
        stale = ([], None, None, None, {"seen": ["oud-bericht"]})
        assert job.save(db, running, stale, utcnow(), {}) == (0, None)
        row = db.get(ReadingSource, source_id)
        assert row.link_domain == "krant.example.nl"
        assert row.cursor == {} and row.lease_until is None and row.last_fetch_at is None
        assert source_id in job.due(db, utcnow())
