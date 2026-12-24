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


def test_a_source_that_cannot_be_saved_does_not_stop_the_others(monkeypatch):
    """B04: a storage error at source two of three: one and three are saved, two reports
    'store' and gives its lease back."""
    ids = []
    for n in range(3):
        with SessionLocal() as db:
            row = ReadingSource(
                user_id=OWNER, kind="feed", name=f"Krant {n}", feed_url=f"{FEED}/{n}",
                identity_hash=f"hash-{n}",
            )
            db.add(row)
            db.commit()
            ids.append(row.id)
    original = job.store_items

    def flaky(db, source, items, now, recent=None):
        if source.id == ids[1]:
            raise RuntimeError("schijf vol")
        return original(db, source, items, now, recent)

    monkeypatch.setattr(job, "store_items", flaky)

    def download(url, **_):
        n = url.rsplit("/", 1)[-1]
        return page(f"v{n}", f"Nieuws uit regio {n} over de nieuwe brug")(url)

    with SessionLocal() as db:
        summary = job.refresh(db, ids, download=download)
    assert summary["sources"] == 3 and summary["errors"] == ["store"]
    assert summary["articles"] == 2
    with SessionLocal() as db:
        rows = {row.id: row for row in db.scalars(select(ReadingSource))}
        assert rows[ids[1]].last_error == "store" and rows[ids[1]].lease_until is None
        assert rows[ids[0]].last_error is None and rows[ids[2]].last_error is None


def test_only_the_duplicate_address_conflict_is_ignored():
    from sqlalchemy.exc import IntegrityError

    from app.reading.store import duplicate_url

    sqlite = IntegrityError(
        "INSERT", {}, Exception(
            "UNIQUE constraint failed: reading_articles.user_id, reading_articles.url_hash"
        ),
    )
    postgres = IntegrityError("INSERT", {}, Exception(
        'duplicate key value violates unique constraint "uq_reading_article_url"'
    ))
    other = IntegrityError("INSERT", {}, Exception(
        'null value in column "title" of relation "reading_articles" violates not-null constraint'
    ))
    assert duplicate_url(sqlite) and duplicate_url(postgres)
    assert not duplicate_url(other)


def _encoded_download(body, encoding, chunk_size=16_384):
    import httpx

    class Streamed(httpx.SyncByteStream):
        """Raw bytes in pieces, as from the network (not read and unpacked by httpx first)."""

        def __iter__(self):
            for start in range(0, len(body), chunk_size):
                yield body[start : start + chunk_size]

    def handler(request):
        assert request.headers["accept-encoding"] == "gzip, deflate"
        headers = {"Content-Encoding": encoding} if encoding else {}
        return httpx.Response(200, stream=Streamed(), headers=headers)

    return handler


def test_download_unpacks_in_steps_and_refuses_a_zip_bomb(monkeypatch):
    """N10: a small compressed answer that unpacks far past the limit stops at the limit."""
    import gzip
    import zlib

    import httpx
    import pytest

    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})

    def use(transport):
        monkeypatch.setattr(
            net, "client", lambda: httpx.Client(transport=transport, follow_redirects=False)
        )

    text = b"<rss>" + b"a" * 5000 + b"</rss>"
    bomb = gzip.compress(b"\0" * 50_000_000)
    assert len(bomb) < 100_000
    cases = [
        (gzip.compress(text), "gzip", text),
        (zlib.compress(text), "deflate", text),
        (zlib.compress(text)[2:-4], "deflate", text),  # raw deflate without zlib header
        (gzip.compress(text[:100]) + gzip.compress(text[100:]), "gzip", text),  # two members
        (text, "", text),
    ]
    for body, encoding, expected in cases:
        for chunk_size in (1, 16_384):
            use(httpx.MockTransport(_encoded_download(body, encoding, chunk_size)))
            assert net.download("https://feed.example.nl/rss").body == expected
    use(httpx.MockTransport(_encoded_download(bomb, "gzip")))
    with pytest.raises(net.FetchError) as caught:
        net.download("https://feed.example.nl/rss", limit=1_000_000)
    assert caught.value.code == "large"
    use(httpx.MockTransport(_encoded_download(b"xx", "br")))
    with pytest.raises(net.FetchError) as caught:
        net.download("https://feed.example.nl/rss")
    assert caught.value.code == "unavailable"


def test_download_rejects_an_incomplete_gzip_member(monkeypatch):
    import gzip

    import httpx
    import pytest

    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})
    member = gzip.compress(b"<rss>Een bericht</rss>")
    for body in (member[:-1], member[:-10], member + member[:-1]):
        transport = httpx.MockTransport(_encoded_download(body, "gzip", chunk_size=1))
        monkeypatch.setattr(net, "client", lambda transport=transport: httpx.Client(
            transport=transport
        ))
        with pytest.raises(net.FetchError) as caught:
            net.download("https://feed.example.nl/rss")
        assert caught.value.code == "unavailable"


def test_next_checked_address_is_tried_when_connecting_fails(monkeypatch):
    """N12: two checked addresses, the first one down: the request goes to the second."""
    import httpx

    tried = []

    def fake(self, request):
        tried.append(request.url.host)
        if request.url.host == "93.184.215.14":
            raise httpx.ConnectError("geweigerd")
        return httpx.Response(200, content=b"<rss></rss>")

    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14", "93.184.215.15"})
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake)
    page = net.download("https://feed.example.nl/rss")
    assert page.body == b"<rss></rss>"
    assert tried == ["93.184.215.14", "93.184.215.15"]


def test_a_whole_download_has_a_time_limit(monkeypatch):
    """N09: a server that keeps sending slowly cannot hold a round up beyond the limit."""
    import time

    import httpx
    import pytest

    class Slow(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(50):
                time.sleep(0.05)
                yield b"a" * 10

    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})
    monkeypatch.setattr(
        net, "client",
        lambda: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(
            200, stream=Slow()))),
    )
    started = time.monotonic()
    with pytest.raises(net.FetchError) as caught:
        net.download("https://feed.example.nl/rss", seconds=0.3)
    assert caught.value.code == "timeout"
    assert time.monotonic() - started < 1.5
