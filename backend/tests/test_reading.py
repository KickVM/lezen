"""Lezen: feed parsing, SSRF protection, dedupe into stories, ranking, actions and scoping.

All feeds, newsletters and addresses here are made up (example.* domains).
"""

import json
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select, update

from app.auth.security import hasher
from app.core.database import SessionLocal
from app.mail.models import MailAccount
from app.reading import (
    catalog,
    feeds,
    net,
    newsletters,
    score,
    teletext,
    text,
)
from app.reading import router as reading_router
from app.reading.models import ReadingArticle, ReadingProfile, ReadingSource
from app.reading.store import FUTURE, aware, cleanup, store_items
from app.users.models import User, utcnow
from app.users.privacy import privacy_export

ORIGIN = {"Origin": "http://localhost:3000"}
OWNER = "test-owner"
FD = "Het Financieele Dagblad"
MAIL_ID = "6f1c2b9e-0c41-4c43-9a55-6d0b3b3f0a01"


def rss(title, items, *, ns_media=True):
    body = "".join(
        f"""<item>
          <title><![CDATA[{item["title"]}]]></title>
          <link>{item["url"]}</link>
          <description><![CDATA[<p>{item.get("intro", "Een korte intro.")}</p>]]></description>
          <pubDate>{item.get("date", "Mon, 23 Nov 2026 08:00:00 +0100")}</pubDate>
          {item.get("extra", "")}
        </item>"""
        for item in items
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"
     xmlns:media="http://search.yahoo.com/mrss/">
  <channel><title>{title}</title><link>https://www.example.nl/</link>{body}</channel>
</rss>""".encode()


def now_rfc(hours_ago=1):
    from email.utils import format_datetime

    return format_datetime(utcnow() - timedelta(hours=hours_ago))


# ---------- Parsing ----------


def test_parse_rss_with_images_authors_and_html_entities():
    data = rss(
        "Dagblad Voorbeeld",
        [
            {
                "title": "Kabinet presenteert plan voor goedkopere energie",
                "url": "https://www.example.nl/economie/plan-energie~b123/?utm_source=rss&id=7",
                "intro": "Het kabinet wil de energierekening verlagen.&nbsp;Lees verder.",
                "extra": "<dc:creator>Anna de Vries</dc:creator><category>Economie</category>"
                '<media:content type="image/jpeg" url="https://img.example.nl/1.jpg"/>',
            },
            {
                "title": "Opinie: waarom de trein beter moet",
                "url": "https://www.example.nl/opinie/trein~b124/",
                "extra": '<enclosure type="image/jpeg" url="http://img.example.nl/insecure.jpg"/>'
                "<author>redactie@example.nl (Bas Jansen)</author>",
            },
            {"title": "Zonder link", "url": "javascript:alert(1)"},
        ],
    )
    feed = feeds.parse(data)
    assert feed["title"] == "Dagblad Voorbeeld"
    first, second = feed["items"]
    assert first["url"] == "https://www.example.nl/economie/plan-energie~b123/?id=7"
    assert first["author"] == "Anna de Vries" and first["categories"] == ["Economie"]
    assert first["image_url"] == "https://img.example.nl/1.jpg"
    assert "Lees verder" in first["summary"] and "<p>" not in first["summary"]
    assert first["published_at"].tzinfo is not None and first["position"] == 0
    # Images must be https; an e-mail author keeps only the name.
    assert second["image_url"] is None and second["author"] == "Bas Jansen"
    assert text.is_long_read("", [], second["title"])


def test_parse_atom_and_rejects_entities_and_garbage():
    atom = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Voorbeeld Weekblad</title>
  <entry><title>Analyse van de woningmarkt</title>
    <link rel="alternate" type="text/html" href="https://weekblad.example.com/a/woningmarkt"/>
    <id>urn:example:1</id><published>2026-11-22T10:00:00Z</published>
    <author><name>Chris Smit</name></author><summary>De markt koelt af.</summary>
    <category term="Wonen"/></entry>
</feed>"""
    item = feeds.parse(atom)["items"][0]
    assert item["url"] == "https://weekblad.example.com/a/woningmarkt"
    assert item["author"] == "Chris Smit" and item["categories"] == ["Wonen"]
    assert item["published_at"].isoformat().startswith("2026-11-22T10:00")
    bomb = b"""<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY a "aaaaaaaaaa">]>
<rss><channel><title>&a;</title></channel></rss>"""
    with pytest.raises(feeds.FeedError):
        feeds.parse(bomb)
    with pytest.raises(feeds.FeedError):
        feeds.parse(b"<html><body>Geen feed</body></html>")


def test_parse_beehiiv_rss_and_ai_report_catalog():
    entry = catalog.BY_KEY["ai-report"]
    assert entry == {
        "key": "ai-report",
        "publisher": "AI Report",
        "name": "AI Report",
        "feed_url": "https://rss.beehiiv.com/feeds/C9s0hmjoc8.xml",
        "section": "AI",
        "site_url": "https://www.aireport.nl",
        "subscribed": False,
        "kind": catalog.FEED,
    }
    beehiiv = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:dc="http://purl.org/dc/elements/1.1/"
     xmlns:content="http://purl.org/rss/1.0/modules/content/"
     xmlns:media="http://search.yahoo.com/mrss/"
     version="2.0">
  <channel>
    <title><![CDATA[AI Voorbeeld]]></title>
    <link>https://nieuws.example.nl</link>
    <item>
      <title><![CDATA[Nieuwe taalmodellen vergeleken]]></title>
      <description><![CDATA[Een overzicht van de belangrijkste updates deze week.]]></description>
      <link>https://nieuws.example.nl/p/taalmodellen-vergeleken?utm_source=beehiiv</link>
      <guid isPermaLink="true">https://nieuws.example.nl/p/taalmodellen-vergeleken</guid>
      <dc:creator><![CDATA[Redactie Voorbeeld]]></dc:creator>
      <pubDate>Mon, 23 Nov 2026 07:00:00 GMT</pubDate>
      <enclosure url="https://media.example.com/cover.png" length="0" type="image/png"/>
      <content:encoded><![CDATA[
        <div><p>Volledige nieuwsbriefinhoud die niet overschrijft.</p></div>
      ]]></content:encoded>
    </item>
    <item>
      <title><![CDATA[Korte editie zonder losse intro]]></title>
      <description><![CDATA[]]></description>
      <link>https://nieuws.example.nl/p/korte-editie</link>
      <pubDate>Tue, 24 Nov 2026 06:30:00 GMT</pubDate>
      <content:encoded><![CDATA[
        <div><p>Eerste alinea uit de volledige feed.</p>
        <img src="https://media.example.com/inline.jpg"/></div>
      ]]></content:encoded>
    </item>
  </channel>
</rss>"""
    feed = feeds.parse(beehiiv)
    assert feed["title"] == "AI Voorbeeld"
    first, second = feed["items"]
    assert first["title"] == "Nieuwe taalmodellen vergeleken"
    assert first["url"] == "https://nieuws.example.nl/p/taalmodellen-vergeleken"
    assert first["summary"] == "Een overzicht van de belangrijkste updates deze week."
    assert first["author"] == "Redactie Voorbeeld"
    assert first["image_url"] == "https://media.example.com/cover.png"
    assert first["published_at"].isoformat().startswith("2026-11-23T07:00")
    assert second["summary"] == "Eerste alinea uit de volledige feed."
    assert second["image_url"] == "https://media.example.com/inline.jpg"


def test_discovery_finds_alternate_link(monkeypatch):
    page = b"""<html><head><title>Voorbeeldkrant</title>
      <link rel="alternate" type="application/rss+xml" title="Voorpagina" href="/rss.xml">
      <link rel="alternate" type="application/rss+xml" href="http://127.0.0.1/rss">
    </head></html>"""
    pages = {
        "https://krant.example.nl/": page,
        "https://krant.example.nl/rss.xml": rss("Voorbeeldkrant", []),
    }

    def download(url, **kwargs):
        return net.Page(url, pages[url], "text/html", None, None)

    found = feeds.discover("https://krant.example.nl/", download)
    assert found == [{"url": "https://krant.example.nl/rss.xml", "title": "Voorpagina"}]


# ---------- Text and stories ----------


def test_url_keys_and_story_matching():
    a = text.article_url("https://WWW.Example.nl/a/b/?utm_medium=x&fbclid=1&page=2#top")
    assert a == "https://www.example.nl/a/b/?page=2"
    assert text.url_key(a) == text.url_key("https://example.nl/a/b?page=2")
    assert text.url_key(a) != text.url_key("https://example.nl/a/c?page=2")
    one = text.title_tokens("Chipbedrijf Voorbeeld haalt na affaire vertrokken topman Jansen terug")
    two = text.title_tokens("Chipconcern Voorbeeld haalt topman Jansen terug")
    other = text.title_tokens("Voetbalclub wint ruim van koploper")
    assert text.same_story(one, two)
    assert not text.same_story(one, other)
    assert text.section_from_url("https://www.example.nl/financiele-markten/123/titel") == (
        "Financiele markten"
    )
    assert text.term_matches("AI", text.fold("Nieuwe regels voor AI in Europa"))
    assert not text.term_matches("AI", text.fold("Een daily update"))
    assert text.term_matches("econom", text.fold("De Economische vooruitzichten"))


# ---------- SSRF ----------


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.nl/feed",
        "http://127.0.0.1/feed",
        "http://10.1.2.3/feed",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/feed",
        "http://[::ffff:127.0.0.1]/feed",
        "http://localhost/feed",
        "http://intranet/feed",
        "http://printer.local/feed",
        "http://user:geheim@example.nl/feed",
        "http://example.nl:8080/feed",
    ],
)
def test_ssrf_addresses_are_refused(url):
    with pytest.raises(net.FetchError):
        net.check_url(url)


def test_ssrf_resolution_and_redirects(monkeypatch):
    monkeypatch.setattr(net, "resolve", lambda host, port: {"192.168.1.20"})
    with pytest.raises(net.FetchError) as error:
        net.download("https://krant.example.nl/rss")
    assert error.value.code == "private"

    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})

    def handler(request):
        if request.url.host == "krant.example.nl":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:80/admin"})
        return httpx.Response(200, content=b"intern")

    monkeypatch.setattr(net, "client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(net.FetchError) as error:
        net.download("https://krant.example.nl/rss")
    assert error.value.code == "private"

    def big(request):
        return httpx.Response(200, content=b"x" * (net.MAX_BYTES + 10))

    monkeypatch.setattr(net, "client", lambda: httpx.Client(transport=httpx.MockTransport(big)))
    with pytest.raises(net.FetchError) as error:
        net.download("https://krant.example.nl/rss")
    assert error.value.code == "large"

    def conditional(request):
        assert request.headers["If-None-Match"] == '"v1"'
        return httpx.Response(304)

    monkeypatch.setattr(
        net, "client", lambda: httpx.Client(transport=httpx.MockTransport(conditional))
    )
    page = net.download("https://krant.example.nl/rss", etag='"v1"')
    assert page.body is None and page.etag == '"v1"'


def test_discover_endpoint_refuses_private_addresses(client, login):
    login()
    response = client.post(
        "/api/reading/discover", json={"url": "http://127.0.0.1/rss"}, headers=ORIGIN
    )
    assert response.status_code == 422
    assert "intern of lokaal netwerk" in response.json()["error"]["message"]


# ---------- Sources, refresh, stories and ranking ----------


def feeds_for_story():
    story = "Topman Jansen keert terug bij chipbedrijf Voorbeeld"
    return {
        "https://fd.nl/?rss": rss(
            "FD",
            [
                {
                    "title": story,
                    "url": "https://www.nrc.nl/nieuws/2026/11/23/topman-jansen-a1",
                    "date": now_rfc(3),
                },
                {
                    "title": "Analyse: wat de terugkeer betekent voor de beurs",
                    "url": "https://www.nrc.nl/nieuws/2026/11/23/analyse-beurs-a2",
                    "date": now_rfc(2),
                    "extra": "<category>Economie</category>",
                },
                {
                    "title": "Gemeenteraad stemt in met nieuw fietsplan",
                    "url": "https://www.nrc.nl/nieuws/2026/11/23/fietsplan-a3",
                    "date": now_rfc(1),
                },
            ],
        ),
        "https://www.volkskrant.nl/voorpagina/rss.xml": rss(
            "VK",
            [
                {
                    "title": "Chipbedrijf Voorbeeld haalt topman Jansen terug",
                    "url": "https://www.volkskrant.nl/tech/topman-jansen~b1/",
                    "date": now_rfc(2),
                },
                # The same address as at NRC: one article, two sources.
                {
                    "title": "Gemeenteraad stemt in met nieuw fietsplan",
                    "url": "https://www.nrc.nl/nieuws/2026/11/23/fietsplan-a3?utm_source=vk",
                    "date": now_rfc(1),
                },
            ],
        ),
        "https://www.ad.nl/home/rss.xml": rss(
            "AD",
            [
                {
                    "title": "Recept: snelle soep voor de winter",
                    "url": "https://www.ad.nl/s/1",
                    "date": now_rfc(4),
                },
                {
                    "title": "Topman Jansen terug bij chipbedrijf Voorbeeld, beurs reageert",
                    "url": "https://www.ad.nl/economie/topman-jansen~a9/",
                    "date": now_rfc(1),
                },
            ],
        ),
    }


@pytest.fixture
def fake_web(monkeypatch):
    pages = feeds_for_story()
    calls = []

    def download(url, *, etag=None, modified=None, accept="*/*", limit=net.MAX_BYTES):
        calls.append(url)
        if etag == "same":
            return net.Page(url, None, "", etag, modified)
        return net.Page(url, pages[url], "application/rss+xml", "same", None)

    monkeypatch.setattr(net, "download", download)
    return calls


def add(client, key, **extra):
    response = client.post(
        "/api/reading/sources", json={"catalog_key": key, **extra}, headers=ORIGIN
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_refresh_dedupes_into_stories_and_ranks(client, login, fake_web):
    login()
    assert client.post("/api/reading/refresh", headers=ORIGIN).status_code == 422
    nrc = add(client, "fd", subscribed=True)
    add(client, "volkskrant", subscribed=False)
    add(client, "ad", subscribed=False)
    again = client.post("/api/reading/sources", json={"catalog_key": "fd"}, headers=ORIGIN)
    assert again.status_code == 409
    listing = client.get("/api/reading/sources").json()
    assert {s["name"] for s in listing["sources"]} == {FD, "de Volkskrant", "AD"}
    assert next(c for c in listing["catalog"] if c["key"] == "fd")["added"] is True

    result = client.post("/api/reading/refresh", headers=ORIGIN)
    assert result.status_code == 200, result.text
    assert result.json() == {"articles": 6, "sources": 3, "failed": 0}
    with SessionLocal() as db:
        rows = db.scalars(select(ReadingArticle)).all()
        assert len(rows) == 6  # the shared fietsplan address is stored once
        shared = next(r for r in rows if "fietsplan" in r.url)
        assert shared.url.endswith("fietsplan-a3") and shared.also[0]["name"] == "de Volkskrant"
        jansen = {r.story_key for r in rows if "jansen" in r.url}
        assert len(jansen) == 1

    # Within twenty seconds the button waits; later, 304 answers add nothing.
    assert client.post("/api/reading/refresh", headers=ORIGIN).status_code == 429
    with SessionLocal() as db:
        db.execute(update(ReadingSource).values(last_fetch_at=utcnow() - timedelta(hours=1)))
        db.commit()
    assert client.post("/api/reading/refresh", headers=ORIGIN).json()["articles"] == 0

    foryou = client.get("/api/reading/articles?view=foryou").json()
    top = foryou["items"][0]
    assert "Jansen" in top["title"] and "Bij 3 kranten" in top["reasons"]
    assert top["source_name"] == FD  # the subscribed newspaper opens first
    assert {s["name"] for s in top["sources"]} == {FD, "de Volkskrant", "AD"}
    assert foryou["total"] == 4 and foryou["has_sources"] is True
    fiets = next(i for i in foryou["items"] if "fietsplan" in i["title"])
    assert "Bij 2 kranten" in fiets["reasons"]
    latest = client.get("/api/reading/articles?view=latest").json()["items"]
    assert latest[0]["published_at"] >= latest[-1]["published_at"]
    per_source = client.get(f"/api/reading/articles?view=sources&source_id={nrc['id']}").json()
    assert all(i["source_id"] == nrc["id"] for i in per_source["items"])
    found = client.get("/api/reading/articles?view=latest&q=fietsplan").json()["items"]
    assert [i["title"] for i in found] == ["Gemeenteraad stemt in met nieuw fietsplan"]


def test_opening_an_alternative_learns_from_the_chosen_newspaper(client, login, fake_web):
    login()
    for key in ("fd", "volkskrant", "ad"):
        add(client, key)
    client.post("/api/reading/refresh", headers=ORIGIN)
    items = client.get("/api/reading/articles?view=latest").json()["items"]
    jansen = next(i for i in items if "Jansen" in i["title"])
    other = next(i for i in items if i["id"] != jansen["id"])
    chosen = next(s for s in jansen["sources"] if s["article_id"] != jansen["id"])
    path = f"/api/reading/articles/{jansen['id']}/state"

    invalid = client.post(
        path, json={"action": "open", "opened_article_id": other["id"]}, headers=ORIGIN
    )
    assert invalid.status_code == 404
    response = client.post(
        path, json={"action": "open", "opened_article_id": chosen["article_id"]}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    assert response.json()["id"] == jansen["id"]
    assert response.json()["opened"] is True
    with SessionLocal() as db:
        weights = db.scalar(select(ReadingProfile)).weights
        assert weights[score.source_key(chosen["source_id"])] == pytest.approx(0.3)
        assert score.source_key(jansen["source_id"]) not in weights
        articles = db.scalars(
            select(ReadingArticle).where(ReadingArticle.story_key == jansen["story_key"])
        ).all()
        assert len(articles) == 3 and all(article.opened_at for article in articles)


def test_actions_learn_and_interests_rank(client, login, fake_web):
    login()
    add(client, "fd")
    add(client, "volkskrant")
    add(client, "ad")
    client.post("/api/reading/refresh", headers=ORIGIN)
    items = client.get("/api/reading/articles?view=latest").json()["items"]
    soup = next(i for i in items if "soep" in i["title"])
    analysis = next(i for i in items if i["title"].startswith("Analyse"))
    assert analysis["long_read"] is True

    opened = client.post(
        f"/api/reading/articles/{analysis['id']}/state", json={"action": "open"}, headers=ORIGIN
    ).json()
    assert opened["opened"] is True
    saved = client.post(
        f"/api/reading/articles/{analysis['id']}/state",
        json={"action": "save", "version": opened["version"]},
        headers=ORIGIN,
    )
    assert saved.json()["saved"] is True
    stale = client.post(
        f"/api/reading/articles/{analysis['id']}/state",
        json={"action": "read", "version": opened["version"]},
        headers=ORIGIN,
    )
    assert stale.status_code == 409
    # Saving twice does not learn twice (the state did not change).
    client.post(
        f"/api/reading/articles/{analysis['id']}/state", json={"action": "save"}, headers=ORIGIN
    )
    with SessionLocal() as db:
        weights = db.scalar(select(ReadingProfile)).weights
    assert weights["section:economie"] == pytest.approx(0.6)
    saved_view = client.get("/api/reading/articles?view=saved").json()["items"]
    assert [i["id"] for i in saved_view] == [analysis["id"]]

    # Marking the Jansen story read removes all three newspapers' articles from Voor jou.
    jansen = next(i for i in items if "Jansen" in i["title"])
    client.post(
        f"/api/reading/articles/{jansen['id']}/state", json={"action": "read"}, headers=ORIGIN
    )
    foryou = client.get("/api/reading/articles?view=foryou").json()["items"]
    assert not any("Jansen" in i["title"] for i in foryou)
    assert len(client.get("/api/reading/articles?view=read").json()["items"]) == 1

    less = client.post(
        f"/api/reading/articles/{soup['id']}/less", json={"target": "source"}, headers=ORIGIN
    )
    assert less.status_code == 200 and less.json()["article"]["hidden"] is True
    learned = less.json()["profile"]["learned"]
    assert any(item["kind"] == "source" and item["weight"] < 0 for item in learned)
    remaining = client.get("/api/reading/articles").json()["items"]
    assert not any("soep" in i["title"] for i in remaining)

    profile = client.get("/api/reading/profile").json()
    updated = client.put(
        "/api/reading/profile",
        json={
            "version": profile["version"],
            "interests": ["fietsplan", "Fietsplan", " "],
            "muted": ["beurs"],
        },
        headers=ORIGIN,
    )
    assert updated.status_code == 200 and updated.json()["interests"] == ["fietsplan"]
    foryou = client.get("/api/reading/articles?view=foryou").json()["items"]
    assert foryou[0]["title"].startswith("Gemeenteraad")
    assert "Past bij: fietsplan" in foryou[0]["reasons"]
    assert not any("beurs" in i["title"].lower() for i in foryou)
    conflict = client.put(
        "/api/reading/profile",
        json={"version": profile["version"], "interests": []},
        headers=ORIGIN,
    )
    assert conflict.status_code == 409
    forgotten = client.post(
        "/api/reading/profile/forget", json={"version": updated.json()["version"]}, headers=ORIGIN
    )
    assert forgotten.json()["learned"] == []
    assert client.get("/api/reading/summary").json()["recommended"] >= 1


def test_owner_scoping_and_privacy(client, login, fake_web):
    login()
    source = add(client, "fd")
    client.post("/api/reading/refresh", headers=ORIGIN)
    article = client.get("/api/reading/articles?view=latest").json()["items"][0]
    client.post(
        f"/api/reading/articles/{article['id']}/state", json={"action": "save"}, headers=ORIGIN
    )
    with SessionLocal() as db:
        db.add(
            User(
                id="reader-other",
                email="lezer@example.com",
                name="Ander",
                password_hash=hasher.hash("another-test-passphrase"),
            )
        )
        db.commit()
        export = privacy_export(db, OWNER)
        assert {"reading_sources", "reading_articles", "reading_profiles"} <= set(export)
        assert len(export["reading_articles"]) == 3
        assert "etag" not in export["reading_sources"][0]
    client.post("/api/auth/logout", headers=ORIGIN)
    client.cookies.clear()
    login(email="lezer@example.com", password="another-test-passphrase")
    assert client.get("/api/reading/articles?view=latest").json()["items"] == []
    assert client.get("/api/reading/sources").json()["sources"] == []
    assert (
        client.post(
            f"/api/reading/articles/{article['id']}/state", json={"action": "read"}, headers=ORIGIN
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/reading/sources/{source['id']}",
            json={"version": source["version"], "enabled": False},
            headers=ORIGIN,
        ).status_code
        == 404
    )
    assert client.get(f"/api/reading/articles?source_id={source['id']}").status_code == 404

    # Removing a source keeps saved articles; cleanup keeps them too.
    client.post("/api/auth/logout", headers=ORIGIN)
    client.cookies.clear()
    login()
    removed = client.delete(
        f"/api/reading/sources/{source['id']}?version={source['version']}", headers=ORIGIN
    )
    assert removed.status_code == 204
    with SessionLocal() as db:
        rows = db.scalars(select(ReadingArticle)).all()
        assert len(rows) == 1 and rows[0].saved_at and rows[0].source_id is None
        db.execute(update(ReadingArticle).values(published_at=utcnow() - timedelta(days=40)))
        db.execute(update(ReadingArticle).values(fetched_at=utcnow() - timedelta(days=40)))
        db.add(
            ReadingArticle(
                user_id=OWNER,
                source_name="Oud",
                url="https://www.example.nl/oud",
                url_hash="oud",
                title="Oud artikel",
                story_key="oud",
                published_at=utcnow() - timedelta(days=40),
                fetched_at=utcnow() - timedelta(days=40),
            )
        )
        db.commit()
        assert cleanup(db, utcnow()) == 1
        assert db.scalar(select(ReadingArticle)).saved_at is not None


def test_custom_feed_is_discovered_on_add(client, login, monkeypatch):
    login()
    pages = {
        "https://blog.example.org/": b'<html><head><link rel="alternate" '
        b'type="application/atom+xml" href="/feed.xml"></head></html>',
        "https://blog.example.org/feed.xml": b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Voorbeeldblog</title></feed>""",
    }

    def download(url, **kwargs):
        return net.Page(url, pages[url], "", None, None)

    monkeypatch.setattr(net, "download", download)
    created = client.post(
        "/api/reading/sources", json={"feed_url": "https://blog.example.org/"}, headers=ORIGIN
    )
    assert created.status_code == 201, created.text
    assert created.json()["name"] == "Voorbeeldblog"
    assert created.json()["feed_url"] == "https://blog.example.org/feed.xml"
    missing = client.post(
        "/api/reading/sources", json={"catalog_key": "bestaat-niet"}, headers=ORIGIN
    )
    assert missing.status_code == 422


# ---------- Newsletters ----------

NEWSLETTER = """<html><body>
<a href="https://www.krant.example.nl/nieuwsbrief/afmelden?u=123">Afmelden voor deze nieuwsbrief</a>
<h2><a href="https://www.krant.example.nl/nieuws/2026/11/23/nieuwe-brug-over-het-ij-a12?utm_campaign=nb&amp;token=persoonlijk">
  Gemeente kiest voor nieuwe brug over het IJ</a></h2>
<a href="https://click.mailer.example.com/ls/click?upn=abc&amp;url=https%3A%2F%2Fwww.krant.example.nl%2Feconomie%2F2026%2F11%2F23%2Fhuizenprijzen-dalen-a13">
  Huizenprijzen dalen voor het eerst in twee jaar</a>
<a href="https://click.mailer.example.com/ls/click?upn=zonder-adres">
  Onbekende link zonder doeladres in tracker</a>
<a href="https://www.krant.example.nl/nieuws/2026/11/23/nieuwe-brug-over-het-ij-a12">Lees meer</a>
<a href="https://andere.example.com/artikel/iets-heel-anders-hier">
  Een link naar een andere site die niet telt</a>
</body></html>"""


def test_newsletter_links_are_extracted_without_tracking():
    items = newsletters.links(NEWSLETTER, "krant.example.nl")
    assert [i["url"] for i in items] == [
        "https://www.krant.example.nl/nieuws/2026/11/23/nieuwe-brug-over-het-ij-a12",
        "https://www.krant.example.nl/economie/2026/11/23/huizenprijzen-dalen-a13",
    ]
    assert items[0]["title"] == "Gemeente kiest voor nieuwe brug over het IJ"
    assert newsletters.default_domain("nieuws@email.krant.example.nl") == "example.nl"
    assert newsletters.default_domain("brief@news.voorbeeld.co.uk") == "voorbeeld.co.uk"
    assert newsletters.sender_matches("brief@mail.krant.example.nl", "@krant.example.nl")
    assert not newsletters.sender_matches("nep@krant-example.nl", "@krant.example.nl")
    with pytest.raises(ValueError):
        newsletters.normalize_sender("geen adres")


def test_newsletter_source_reads_mail_read_only(client, login, monkeypatch):
    from app.mail.router import password_context
    from app.reading.security import seal

    with SessionLocal() as db:
        db.add(
            MailAccount(
                id=MAIL_ID,
                user_id=OWNER,
                provider="imap",
                name="Privé",
                email="eigenaar@example.com",
                imap_host="imap.example.com",
                imap_port=993,
                username="eigenaar@example.com",
                password_ciphertext=seal(
                    {"password": "test-mail-password"}, OWNER, password_context(MAIL_ID)
                ),
                folder="INBOX",
                use_ssl=True,
            )
        )
        db.commit()
    login()
    created = client.post(
        "/api/reading/sources",
        json={
            "kind": "newsletter",
            "mail_account_id": MAIL_ID,
            "sender": "@krant.example.nl",
            "name": "Krant ochtendbrief",
        },
        headers=ORIGIN,
    )
    assert created.status_code == 201, created.text
    assert created.json()["link_domain"] == "example.nl"
    requests = []

    def fake_fetch_messages(**kwargs):
        requests.append(kwargs)
        return [
            {
                "id": "imap:INBOX:m1",
                "sender": {"email": "ochtend@krant.example.nl"},
                "received_at": "2026-11-23T06:00:00+00:00",
                "html_body": NEWSLETTER,
            }
        ]

    monkeypatch.setattr("app.mail.imap.fetch_messages", fake_fetch_messages)
    with SessionLocal() as db:
        db.execute(update(ReadingSource).values(last_fetch_at=None))
        db.commit()
    result = client.post("/api/reading/refresh", headers=ORIGIN).json()
    assert result["articles"] == 2 and result["failed"] == 0
    assert requests[0]["sender"] == "@krant.example.nl"
    assert requests[0]["days"] == 3
    # A second run skips the newsletter it already read.
    with SessionLocal() as db:
        db.execute(update(ReadingSource).values(last_fetch_at=None))
        db.commit()
    assert client.post("/api/reading/refresh", headers=ORIGIN).json()["articles"] == 0
    other = client.post(
        "/api/reading/sources",
        json={
            "kind": "newsletter",
            "mail_account_id": "00000000-0000-4000-8000-000000000000",
            "sender": "@x.example",
        },
        headers=ORIGIN,
    )
    assert other.status_code in {404, 422}


# ---------- Score ----------


def article(**values):
    base = {
        "source_id": "s1",
        "source_name": "Krant",
        "title": "Iets",
        "summary": "",
        "section": "",
        "topics": [],
        "also": [],
        "position": 10,
        "long_read": False,
        "published_at": utcnow() - timedelta(hours=5),
    }
    return SimpleNamespace(**(base | values))


def test_score_explains_itself_and_fades():
    now = utcnow()
    profile = SimpleNamespace(interests=["klimaat"], muted=["voetbal"], weights={})
    plain = score.score_story([article()], profile, set(), now)
    assert plain["reasons"] == []
    covered = score.score_story(
        [article(), article(source_id="s2", source_name="Ander", position=0)], profile, set(), now
    )
    assert covered["score"] > plain["score"]
    assert covered["reasons"][:2] == ["Bij 2 kranten", "Bovenaan bij Ander"]
    liked = score.score_story([article(title="Nieuw klimaatakkoord")], profile, {"s1"}, now)
    assert "Past bij: klimaat" in liked["reasons"] and "Uit je abonnement" in liked["reasons"]
    muted = score.score_story([article(title="Voetbal: uitslagen")], profile, set(), now)
    assert muted["muted"] is True
    old = score.score_story([article(published_at=now - timedelta(hours=40))], profile, set(), now)
    assert old["score"] < plain["score"]
    weights = score.learn({}, article(section="Opinie", topics=["klimaat"]), "save")
    assert weights == {"source:s1": 0.6, "section:opinie": 0.4, "topic:klimaat": 0.25}
    weights = score.less(weights, article(section="Opinie"), "section")
    assert weights["section:opinie"] == -1.5
    profile.weights = {"source:s1": 3.0}
    assert (
        "Van een bron die je vaak leest"
        in score.score_story([article()], profile, set(), now)["reasons"]
    )


# ---------- Catalog and Teletekst ----------


def test_catalog_defaults_follow_the_owners_subscriptions(client, login, monkeypatch):
    paid = {k for k, item in catalog.BY_KEY.items() if item["subscribed"]}
    assert {"ft", "fd", "ftm", "volkskrant", "ad"} <= paid
    assert not {"nos", "at5", "rtv-utrecht", "nu", "nos-teletekst", "ai-report"} & paid
    login()
    assert add(client, "ftm")["subscribed"] is True
    assert add(client, "nos")["subscribed"] is False
    ai_report = add(client, "ai-report")
    assert ai_report["subscribed"] is False and ai_report["section"] == "AI"
    assert add(client, "ad", subscribed=False)["subscribed"] is False
    assert add(client, "nos-teletekst")["kind"] == "teletext"


def teletext_page(lines):
    body = chr(10).join(f"<span>{line}</span>" for line in lines)
    return json.dumps({"prevPage": "100", "content": body}).encode()


def test_teletext_headlines_from_public_page_data(client, login, monkeypatch):
    pages = {
        "101": teletext_page(
            [
                "  NOS Teletekst 101 ",
                "\uf020\uf07c J  O  U  R  N  A  A  L",
                " Brug over het IJ gaat open....... 104",
                " Kabinet wil minder regels........ 106",
                "   nieuwsoverzicht 102,103 - www.nos.nl ",
            ]
        ),
        "104": teletext_page(
            [
                "  NOS Teletekst 104 ",
                "   Nieuwe brug over het IJ gaat open   ",
                " De nieuwe brug tussen Noord en het",
                " centrum gaat vandaag open.Fietsers",
                " kunnen er direct overheen.",
                " nieuws  binnenland  buitenland  sport",
            ]
        ),
        "106": b"geen json",
    }

    def download(url, **kwargs):
        return net.Page(url, pages[url.rsplit("/", 1)[1]], "application/json", None, None)

    items = teletext.fetch(download)
    assert [(i["title"], i["url"]) for i in items] == [
        ("Nieuwe brug over het IJ gaat open", "https://nos.nl/teletekst#104"),
        ("Kabinet wil minder regels", "https://nos.nl/teletekst#106"),
    ]
    assert items[0]["summary"] == (
        "De nieuwe brug tussen Noord en het centrum gaat vandaag open. Fietsers kunnen er "
        "direct overheen."
    )
    # A page number gets a new story later: the identity includes the headline.
    login()
    add(client, "nos-teletekst")
    monkeypatch.setattr(net, "download", download)
    assert client.post("/api/reading/refresh", headers=ORIGIN).json()["articles"] == 2
    pages["104"] = teletext_page(["  NOS Teletekst 104 ", " Ander nieuws op pagina 104", " Tekst."])
    with SessionLocal() as db:
        db.execute(update(ReadingSource).values(last_fetch_at=None))
        db.commit()
    assert client.post("/api/reading/refresh", headers=ORIGIN).json()["articles"] == 1


def test_section_feeds_show_shared_url_in_both_sources(client, login, monkeypatch):
    """Two sections of the same newspaper (e.g. NOS Nieuws + NOS Binnenland) deliver the same URL:
    both sources show the article under view=sources, including when matched via `also`."""
    login()
    nos = add(client, "nos")
    binnenland = add(client, "nos-binnenland")
    economie = add(client, "nos-economie")
    shared_url = "https://nos.nl/artikel/999001-spoorwerk-zomer"
    pages = {
        catalog.BY_KEY["nos"]["feed_url"]: rss(
            "NOS Nieuws",
            [
                {
                    "title": "Spoorwerk zorgt voor omleidingen in de zomer",
                    "url": shared_url,
                    "date": now_rfc(0.25),
                }
            ],
        ),
        catalog.BY_KEY["nos-binnenland"]["feed_url"]: rss(
            "NOS Binnenland",
            [
                {
                    "title": "Spoorwerk zorgt voor omleidingen in de zomer",
                    "url": f"{shared_url}?utm_source=binnenland",
                    "date": now_rfc(0.25),
                },
                {
                    "title": "Ouder binnenlandbericht van gisteren",
                    "url": "https://nos.nl/artikel/999000-ouder-bericht",
                    "date": now_rfc(18),
                },
            ],
        ),
        catalog.BY_KEY["nos-economie"]["feed_url"]: rss(
            "NOS Economie",
            [
                {
                    "title": "Ander economisch nieuwsbericht",
                    "url": "https://nos.nl/artikel/999002-economie",
                    "date": now_rfc(2),
                }
            ],
        ),
    }

    def download(url, **kwargs):
        return net.Page(url, pages[url], "application/rss+xml", None, None)

    monkeypatch.setattr(net, "download", download)
    refreshed = client.post("/api/reading/refresh", headers=ORIGIN)
    assert refreshed.status_code == 200, refreshed.text

    # Also verify a row with JSON null / empty `also` does not break source filtering.
    with SessionLocal() as db:
        db.execute(
            update(ReadingArticle)
            .where(ReadingArticle.url == "https://nos.nl/artikel/999002-economie")
            .values(also=None)
        )
        db.commit()

    nos_items = client.get(f"/api/reading/articles?view=sources&source_id={nos['id']}").json()[
        "items"
    ]
    binnenland_items = client.get(
        f"/api/reading/articles?view=sources&source_id={binnenland['id']}"
    ).json()["items"]
    economie_items = client.get(
        f"/api/reading/articles?view=sources&source_id={economie['id']}"
    ).json()["items"]

    assert [i["url"] for i in nos_items] == [shared_url]
    assert [i["url"] for i in binnenland_items] == [
        shared_url,
        "https://nos.nl/artikel/999000-ouder-bericht",
    ]
    assert {s["source_id"] for s in binnenland_items[0]["sources"]} == {nos["id"], binnenland["id"]}
    assert [i["url"] for i in economie_items] == ["https://nos.nl/artikel/999002-economie"]

    # pick_lead picks an article matching source_id via `also` cleanly (even if another has None).
    older = article(
        id="a1", source_id="s-other", also=None, published_at=utcnow() - timedelta(hours=5)
    )
    via_also = article(
        id="a2",
        source_id="s-nos",
        also=[{"source_id": "s-binnenland", "name": "NOS Binnenland"}],
        published_at=utcnow() - timedelta(hours=1),
    )
    assert reading_router.pick_lead([older, via_also], set(), source_id="s-binnenland").id == "a2"


def test_latest_view_uses_newest_article_in_grouped_story(client, login, monkeypatch):
    """In Nieuwste, a grouped story with an older subscribed article (18h ago) and a fresh article
    (10m ago) shows the fresh article and timestamp at the top instead of jumping back 18 hours."""
    login()
    add(client, "fd", subscribed=True)
    add(client, "nos", subscribed=False)
    recent_time = utcnow() - timedelta(minutes=10)
    old_time = utcnow() - timedelta(hours=18)
    from email.utils import format_datetime

    pages = {
        catalog.BY_KEY["fd"]["feed_url"]: rss(
            "FD",
            [
                {
                    "title": "Chipbedrijf Voorbeeld haalt topman Jansen terug na conflict",
                    "url": "https://fd.nl/tech/1001-topman-jansen",
                    "date": format_datetime(old_time),
                }
            ],
        ),
        catalog.BY_KEY["nos"]["feed_url"]: rss(
            "NOS Nieuws",
            [
                {
                    "title": "Chipbedrijf Voorbeeld haalt topman Jansen terug",
                    "url": "https://nos.nl/artikel/2001-topman-jansen",
                    "date": format_datetime(recent_time),
                },
                {
                    "title": "Treinverkeer rond Utrecht hervat na storing",
                    "url": "https://nos.nl/artikel/2002-treinverkeer",
                    "date": now_rfc(3),
                },
            ],
        ),
    }

    def download(url, **kwargs):
        return net.Page(url, pages[url], "application/rss+xml", None, None)

    monkeypatch.setattr(net, "download", download)
    assert client.post("/api/reading/refresh", headers=ORIGIN).status_code == 200

    latest = client.get("/api/reading/articles?view=latest").json()["items"]
    assert len(latest) == 2
    assert "Jansen" in latest[0]["title"]
    assert latest[0]["source_name"] == "NOS Nieuws"
    assert latest[0]["published_at"] > latest[1]["published_at"]
    assert {s["name"] for s in latest[0]["sources"]} == {FD, "NOS Nieuws"}

    # Voor jou keeps preferring the subscribed newspaper as lead.
    foryou = client.get("/api/reading/articles?view=foryou").json()["items"]
    jansen_foryou = next(i for i in foryou if "Jansen" in i["title"])
    assert jansen_foryou["source_name"] == FD


def test_store_items_updates_published_at_when_newer():
    """Updated articles (e.g. liveblogs) move forward to a newer published_at, bounded by FUTURE."""
    now = utcnow()
    old_at = now - timedelta(hours=18)
    updated_at = now - timedelta(minutes=15)
    with SessionLocal() as db:
        nos = ReadingSource(
            user_id=OWNER,
            kind="feed",
            name="NOS Nieuws",
            feed_url="https://feeds.nos.nl/nosnieuwsalgemeen",
            site_url="https://nos.nl",
            identity_hash="nos-store-test",
            cursor={},
        )
        binnenland = ReadingSource(
            user_id=OWNER,
            kind="feed",
            name="NOS Binnenland",
            feed_url="https://feeds.nos.nl/nosnieuwsbinnenland",
            site_url="https://nos.nl",
            identity_hash="nos-binnenland-store-test",
            cursor={},
        )
        db.add_all([nos, binnenland])
        db.flush()

        liveblog_url = "https://nos.nl/liveblog/123456-verkiezingen"
        assert (
            store_items(
                db,
                nos,
                [{"url": liveblog_url, "title": "Liveblog start", "published_at": old_at}],
                now,
            )
            == 1
        )
        db.flush()

        # Older or missing timestamp must not move published_at backward or bump it to now.
        assert (
            store_items(
                db,
                nos,
                [
                    {
                        "url": liveblog_url,
                        "title": "Liveblog start",
                        "published_at": old_at - timedelta(hours=2),
                    }
                ],
                now,
            )
            == 0
        )
        assert (
            store_items(
                db,
                nos,
                [{"url": liveblog_url, "title": "Liveblog zonder tijd", "published_at": None}],
                now,
            )
            == 0
        )
        row = db.scalar(select(ReadingArticle).where(ReadingArticle.url == liveblog_url))
        assert aware(row.published_at) == aware(old_at)

        # Newer timestamp from the same source updates published_at.
        assert (
            store_items(
                db,
                nos,
                [
                    {
                        "url": liveblog_url,
                        "title": "Liveblog bijgewerkt",
                        "published_at": updated_at,
                    }
                ],
                now,
            )
            == 0
        )
        db.flush()
        assert aware(row.published_at) == aware(updated_at)
        assert row.title == "Liveblog bijgewerkt"

        # Newer timestamp from a second section feed also updates published_at and adds `also`.
        even_newer = now - timedelta(minutes=5)
        assert (
            store_items(
                db,
                binnenland,
                [
                    {
                        "url": liveblog_url,
                        "title": "Liveblog bijgewerkt",
                        "published_at": even_newer,
                    }
                ],
                now,
            )
            == 0
        )
        db.flush()
        assert aware(row.published_at) == aware(even_newer)
        assert [a["source_id"] for a in row.also] == [binnenland.id]

        # Far-future timestamp (> now + FUTURE) is bounded and never stored past now + FUTURE.
        assert (
            store_items(
                db,
                nos,
                [
                    {
                        "url": liveblog_url,
                        "title": "Liveblog met toekomstige tijd",
                        "published_at": now + FUTURE + timedelta(hours=5),
                    }
                ],
                now,
            )
            == 0
        )
        db.flush()
        assert aware(row.published_at) <= aware(now) + FUTURE
        assert aware(row.published_at) == aware(now)
