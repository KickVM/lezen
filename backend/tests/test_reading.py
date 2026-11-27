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
from app.reading.fulltext import body_context
from app.reading.models import ReadingArticle, ReadingProfile, ReadingSource
from app.reading.security import seal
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
        assert weights[score.source_key(chosen["source_id"])] == pytest.approx(0.35)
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
    assert weights["section:economie"] == pytest.approx(0.7)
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
    assert weights == {"source:s1": 0.65, "section:opinie": 0.45, "topic:klimaat": 0.35}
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
    picked = reading_router.pick_lead([older, via_also], set(), source_ids=["s-binnenland"])
    assert picked.id == "a2"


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


# ---------- Teletekst-weergave ----------


def test_score_teletext_weighs_news_importance():
    now = utcnow()
    profile = SimpleNamespace(interests=["klimaat"], muted=["voetbal"], weights={})

    def rate(articles, **extra):
        return score.score_teletext(articles, extra.get("profile", profile), set(), now)

    quiet = rate([article()])
    assert quiet["important"] is False and quiet["reasons"] == [] and quiet["muted"] is False

    covered = rate([article(), article(source_id="s2", source_name="Ander")])
    assert covered["important"] is True and covered["reasons"][0] == "Bij 2 kranten"
    assert covered["score"] > quiet["score"]
    also = rate([article(also=[{"name": "Ander"}, {"name": "Derde"}])])
    assert also["important"] is True and "Bij 3 kranten" in also["reasons"]

    for teletext_item in (
        article(url="https://nos.nl/teletekst#104"),
        article(section="Teletekst", url="https://voorbeeld.nl/x"),
    ):
        result = rate([teletext_item])
        assert result["important"] is True and "NOS Teletekst" in result["reasons"]

    # Top of a feed: positions 0 and 1 count as important, position 2 only gives points.
    assert rate([article(position=0)])["reasons"] == ["Hoofdpunt"]
    assert rate([article(position=1)])["important"] is True
    third = rate([article(position=2)])
    assert third["important"] is False and third["reasons"] == ["Bovenaan"]
    assert third["score"] > quiet["score"]

    # A front-page section only counts near the top of the feed.
    assert rate([article(section="Voorpagina", position=4)])["important"] is True
    assert rate([article(section="Voorpagina", position=5)])["important"] is False
    assert "Voorpagina" in rate([article(section="Voorpagina", position=4)])["reasons"]

    # Own interests: a small bonus, important only near the top.
    liked_low = rate([article(title="Nieuw klimaatakkoord", position=5)])
    liked_high = rate([article(title="Nieuw klimaatakkoord", position=4)])
    assert liked_low["important"] is False and liked_high["important"] is True
    assert liked_low["score"] > quiet["score"]
    assert "Past bij: klimaat" in liked_high["reasons"]
    assert rate([article(title="Nieuw klimaatakkoord", position=5)], profile=None)["score"] < (
        liked_low["score"]
    )

    # Muted terms exclude, even for a big story.
    muted = rate(
        [article(title="Voetbal: uitslagen"), article(source_id="s2", source_name="Ander")]
    )
    assert muted["muted"] is True and muted["important"] is False

    # Shorter half-life than the personal ranking: about ten hours.
    fresh = rate([article(published_at=now, position=0)])["score"]
    older = rate([article(published_at=now - timedelta(hours=10), position=0)])["score"]
    assert older == pytest.approx(fresh / 2, rel=0.01)
    foryou_fresh = score.score_story([article(published_at=now, position=0)], profile, set(), now)
    foryou_old = score.score_story(
        [article(published_at=now - timedelta(hours=10), position=0)], profile, set(), now
    )
    assert older / fresh < foryou_old["score"] / foryou_fresh["score"]


def test_teletext_brief_uses_summary_cluster_and_full_text():
    lead = article(
        title="Brug over het IJ gaat open",
        summary="Brug over het IJ gaat open: De nieuwe brug tussen Noord en het centrum gaat "
        "vandaag open.   Fietsers kunnen er direct overheen.",
    )
    assert teletext.teletext_brief([lead], lead) == (
        "De nieuwe brug tussen Noord en het centrum gaat vandaag open. "
        "Fietsers kunnen er direct overheen."
    )

    # Without an intro of its own, the intro of another article in the story is used.
    bare = article(title="Kabinet wil minder regels", summary="")
    other = article(
        title="Minder regels voor bedrijven",
        summary="Het kabinet wil regels voor bedrijven halveren. Dat staat in een brief.",
    )
    assert teletext.teletext_brief([bare, other], bare) == other.summary

    # Without any intro: the first two paragraphs of the full text, short ones skipped.
    blocks = [
        {"type": "h", "text": "Tussenkop die niet telt"},
        {"type": "p", "text": "Kort."},
        {"type": "p", "text": "De gemeente heeft het plan voor de nieuwe fietsroute goedgekeurd."},
        {"type": "p", "text": "Aannemers kunnen zich vanaf volgende week inschrijven."},
        {"type": "p", "text": "Deze derde alinea hoort er niet meer bij in het korte bericht."},
    ]
    full = article(title="Fietsroute", summary="", body_status="full")
    brief = teletext.teletext_brief([full], full, body_getter=lambda a: blocks)
    assert brief == (
        "De gemeente heeft het plan voor de nieuwe fietsroute goedgekeurd. "
        "Aannemers kunnen zich vanaf volgende week inschrijven."
    )
    teaser = article(title="Fietsroute", summary="", body_status="teaser")
    assert teletext.teletext_brief([teaser], teaser, body_getter=lambda a: blocks) == ""
    assert teletext.teletext_brief([bare], bare) == ""
    # A summary that only repeats the headline carries no information.
    echo = article(title="Fietsroute goedgekeurd", summary="Fietsroute goedgekeurd.")
    assert teletext.teletext_brief([echo], echo) == ""
    # A headline that starts a longer sentence is not stripped (no sentence starting lowercase).
    clause = article(title="Chipbedrijf haalt topman terug", summary="Chipbedrijf haalt topman "
                     "terug, zo meldt het bedrijf. De beurs reageerde direct.")
    assert teletext.teletext_brief([clause], clause) == clause.summary
    # Only a whole word counts as a repeat of the headline.
    near = article(title="Brug", summary="Bruggen in de stad worden de komende jaren vervangen.")
    assert teletext.teletext_brief([near], near) == near.summary


def test_teletext_brief_breaks_on_sentences_and_words():
    sentence = "Dit is een korte zin over het nieuws van vandaag in de stad."
    long_text = " ".join([sentence] * 12)
    lead = article(title="Iets anders", summary=long_text)
    brief = teletext.teletext_brief([lead], lead)
    assert len(brief) <= teletext.BRIEF_LIMIT
    assert brief.endswith(".") and not brief.endswith("…")
    assert len(teletext.sentences(brief)) <= teletext.BRIEF_SENTENCES
    assert brief == " ".join([sentence] * 4)

    # Five short sentences: never more than four.
    short = article(title="X", summary="Een. Twee. Drie. Vier. Vijf. Zes.")
    assert teletext.teletext_brief([short], short) == "Een. Twee. Drie. Vier."

    # One very long sentence is cut at a word, with an ellipsis, within the limit.
    words = " ".join(f"woord{i}" for i in range(200))
    run_on = article(title="Iets", summary=words)
    cut = teletext.teletext_brief([run_on], run_on)
    assert cut.endswith("…") and len(cut) <= teletext.BRIEF_LIMIT
    assert cut[:-1].split(" ")[-1] in words.split(" ")

    # Initials and abbreviations do not end a sentence.
    names = article(
        title="Iets",
        summary="Minister J. de Vries sprak met dr. Jansen over het plan. Daarna volgde een debat.",
    )
    assert teletext.sentences(names.summary) == [
        "Minister J. de Vries sprak met dr. Jansen over het plan.",
        "Daarna volgde een debat.",
    ]


def insert_story(db, key, title, *, sources=("NOS Nieuws",), position=10, hours=1, **extra):
    """Add one story (one article per source, sharing a story_key) and return its articles."""
    rows = []
    for name in sources:
        url = f"https://voorbeeld.nl/{name.lower().replace(' ', '-')}/{key}"
        values = {
            "user_id": OWNER,
            "source_name": name,
            "url": url,
            "url_hash": url,
            "title": title,
            "summary": f"Korte intro bij {title}.",
            "story_key": key,
            "position": position,
            "published_at": utcnow() - timedelta(hours=hours),
            "topics": [],
            "also": [],
            "version": 1,
        } | extra
        row = ReadingArticle(**values)
        db.add(row)
        rows.append(row)
    db.commit()
    return rows


def teletext_items(client, query=""):
    response = client.get(f"/api/reading/articles?view=teletext{query}")
    assert response.status_code == 200, response.text
    return response.json()


def test_teletext_view_selects_important_stories_in_24_hours(client, login):
    login()
    with SessionLocal() as db:
        for number in range(17):  # more important stories than the 15 pages
            insert_story(
                db, f"groot-{number}", f"Groot nieuws {number}", sources=("NOS Nieuws", "AD"),
                hours=1 + number,
            )
        insert_story(db, "klein", "Klein bericht", position=12, hours=1)
        insert_story(db, "verborgen", "Verborgen nieuws", sources=("NOS Nieuws", "AD"), hours=1,
                     hidden_at=utcnow())
        insert_story(db, "voetbal", "Voetbal: grote uitslag", sources=("NOS Nieuws", "AD"), hours=1)
        insert_story(db, "gelezen", "Gelezen groot nieuws", sources=("NOS Nieuws", "AD"), hours=2,
                     read_at=utcnow())
        insert_story(db, "oud", "Groot nieuws van gisteren", sources=("NOS Nieuws", "AD"),
                     hours=30)
        db.add(ReadingProfile(user_id=OWNER, interests=[], muted=["voetbal"], weights={}))
        db.commit()

    data = teletext_items(client)
    items = data["items"]
    assert data["total"] == 15 and len(items) == 15 == reading_router.TELETEXT_LIMIT
    assert [i["page_number"] for i in items] == list(range(102, 117))
    titles = [i["title"] for i in items]
    assert not {"Klein bericht", "Verborgen nieuws", "Voetbal: grote uitslag"} & set(titles)
    assert "Groot nieuws van gisteren" not in titles  # five or more important stories in 24 hours
    assert "Gelezen groot nieuws" in titles  # read stories keep their page number
    assert next(i for i in items if i["title"] == "Gelezen groot nieuws")["read"] is True
    scores = [i["score"] for i in items]
    assert scores == sorted(scores, reverse=True)
    assert all(i["brief"] == f"Korte intro bij {i['title']}." for i in items)
    assert all("Bij 2 kranten" in i["reasons"] for i in items)
    assert {s["name"] for s in items[0]["sources"]} == {"NOS Nieuws", "AD"}

    # Paging keeps the page numbers.
    second = teletext_items(client, "&offset=13&limit=5")
    assert [i["page_number"] for i in second["items"]] == [115, 116]
    assert second["total"] == 15

    # The other views do not carry the Teletekst fields.
    for view in ("foryou", "latest"):
        other = client.get(f"/api/reading/articles?view={view}").json()["items"]
        assert other and all("page_number" not in i and "brief" not in i for i in other)

    found = teletext_items(client, "&q=gelezen")["items"]
    assert [i["title"] for i in found] == ["Gelezen groot nieuws"]
    assert found[0]["page_number"] == 102


def test_teletext_view_falls_back_to_48_hours_and_quiet_feeds(client, login):
    login()
    with SessionLocal() as db:
        insert_story(db, "a", "Nieuw bericht A", sources=("NOS Nieuws", "AD"), hours=1)
        insert_story(db, "b", "Nieuw bericht B", position=0, hours=2)
        insert_story(db, "c", "Van gisteren C", sources=("NOS Nieuws", "AD"), hours=30)
        insert_story(db, "d", "Van gisteren D", sources=("NOS Nieuws", "AD"), hours=40)
        insert_story(db, "e", "Van eergisteren E", sources=("NOS Nieuws", "AD"), hours=60)
        insert_story(db, "f", "Kleine blog F", position=9, hours=3)
    titles = [i["title"] for i in teletext_items(client)["items"]]
    assert set(titles) == {
        "Nieuw bericht A",
        "Nieuw bericht B",
        "Van gisteren C",
        "Van gisteren D",
    }

    # Fewer than three important stories even in 48 hours: the best recent stories instead.
    with SessionLocal() as db:
        for row in db.scalars(select(ReadingArticle)):
            db.delete(row)
        db.commit()
        for number in range(11):
            insert_story(db, f"blog-{number}", f"Blogbericht {number}", position=5 + number,
                         hours=1 + number)
        insert_story(db, "blog-oud", "Oud blogbericht", position=5, hours=100)
        insert_story(db, "blog-verborgen", "Verborgen blog", position=5, hours=1,
                     hidden_at=utcnow())
    data = teletext_items(client)
    assert len(data["items"]) == reading_router.TELETEXT_QUIET_LIMIT == 8
    assert [i["page_number"] for i in data["items"]] == list(range(102, 110))
    titles = {i["title"] for i in data["items"]}
    assert "Oud blogbericht" not in titles and "Verborgen blog" not in titles
    assert "Blogbericht 0" in titles


def test_teletext_view_shows_teletext_source_and_full_text_brief(client, login):
    login()
    with SessionLocal() as db:
        insert_story(
            db, "tt", "Brug over het IJ gaat open", sources=("NOS Teletekst",), position=11,
            hours=1, url="https://nos.nl/teletekst#104", url_hash="tt104", summary="",
        )
        full = insert_story(
            db, "volledig", "Gemeente keurt fietsroute goed", sources=("AD", "NOS Nieuws"),
            hours=2, summary="",
        )[0]
        full.body_status = "full"
        full.body_words = 120
        full.body_ciphertext = seal(
            {
                "blocks": [
                    {"type": "p", "text": text}
                    for text in (
                        "De gemeente heeft het plan voor de fietsroute goedgekeurd.",
                        "Aannemers kunnen zich vanaf volgende week inschrijven.",
                        "Een derde alinea blijft buiten de korte samenvatting.",
                    )
                ]
            },
            OWNER,
            body_context(full.id),
        )
        db.commit()
    items = teletext_items(client)["items"]
    by_title = {i["title"]: i for i in items}
    assert "NOS Teletekst" in by_title["Brug over het IJ gaat open"]["reasons"]
    assert by_title["Brug over het IJ gaat open"]["brief"] == ""
    assert by_title["Gemeente keurt fietsroute goed"]["brief"] == (
        "De gemeente heeft het plan voor de fietsroute goedgekeurd. "
        "Aannemers kunnen zich vanaf volgende week inschrijven."
    )


def test_teletext_view_requires_login_and_is_private(client, login):
    assert client.get("/api/reading/articles?view=teletext").status_code == 401
    login()
    with SessionLocal() as db:
        db.add(
            User(
                id="ander",
                email="ander@voorbeeld.nl",
                name="Ander",
                password_hash=hasher.hash("een-ander-wachtwoord"),
                is_active=True,
            )
        )
        db.commit()
        insert_story(db, "x", "Nieuws van een ander", sources=("NOS Nieuws", "AD"), user_id="ander")
    assert teletext_items(client)["items"] == []


# ---------- Several sources at once and suggestions ----------


def insert_source(db, name, **extra):
    owner = extra.pop("user_id", OWNER)
    row = ReadingSource(
        user_id=owner,
        kind="feed",
        name=name,
        feed_url=f"https://voorbeeld.nl/{name.lower().replace(' ', '-')}/rss",
        identity_hash=f"hash-{name}-{owner}",
        **extra,
    )
    db.add(row)
    db.commit()
    return row.id


def test_articles_filter_on_one_or_several_sources(client, login):
    login()
    with SessionLocal() as db:
        voor = insert_source(db, "Krant Voorpagina")
        opinie = insert_source(db, "Krant Opinie")
        andere = insert_source(db, "Andere krant")
        insert_story(db, "a", "Voorpaginabericht", source_id=voor, hours=1)
        insert_story(db, "b", "Opiniestuk", source_id=opinie, hours=2)
        insert_story(db, "c", "Bericht elders", source_id=andere, hours=3)
        insert_story(db, "d", "Gedeeld bericht", source_id=voor, hours=4, also=[
            {"source_id": opinie, "name": "Krant Opinie"}
        ])

    def titles(*ids):
        query = "&".join(f"source_id={value}" for value in ids)
        response = client.get(f"/api/reading/articles?view=sources&{query}")
        assert response.status_code == 200, response.text
        return [item["title"] for item in response.json()["items"]]

    assert titles(voor) == ["Voorpaginabericht", "Gedeeld bericht"]
    assert titles(opinie) == ["Opiniestuk", "Gedeeld bericht"]
    assert titles(voor, opinie) == ["Voorpaginabericht", "Opiniestuk", "Gedeeld bericht"]
    assert titles(voor, opinie, voor) == titles(voor, opinie)  # dubbele id's tellen één keer
    assert titles(voor, andere, opinie) == [
        "Voorpaginabericht", "Opiniestuk", "Bericht elders", "Gedeeld bericht",
    ]
    everything = client.get("/api/reading/articles?view=sources").json()
    assert everything["total"] == 4


def test_article_filter_checks_ownership_of_every_source(client, login):
    login()
    with SessionLocal() as db:
        db.add(
            User(
                id="ander",
                email="ander@voorbeeld.nl",
                name="Ander",
                password_hash=hasher.hash("een-ander-wachtwoord"),
                is_active=True,
            )
        )
        db.commit()
        mine = insert_source(db, "Mijn krant")
        theirs = insert_source(db, "Hun krant", user_id="ander")
        insert_story(db, "m", "Mijn bericht", source_id=mine)
    ok = client.get(f"/api/reading/articles?view=sources&source_id={mine}")
    assert ok.status_code == 200 and ok.json()["total"] == 1
    mixed = client.get(f"/api/reading/articles?view=sources&source_id={mine}&source_id={theirs}")
    assert mixed.status_code == 404
    unknown = client.get(
        "/api/reading/articles?view=sources&source_id=00000000-0000-0000-0000-000000000000"
    )
    assert unknown.status_code == 404
    assert client.get("/api/reading/articles?source_id=geen-uuid").status_code == 422


def test_pick_lead_prefers_any_of_the_chosen_sources():
    newer = article(id="n", source_id="s-x", also=[], published_at=utcnow() - timedelta(hours=1))
    older = article(id="o", source_id="s-b", also=[], published_at=utcnow() - timedelta(hours=6))
    plain = article(id="p", source_id="s-z", also=[], position=0)
    assert reading_router.pick_lead([newer, older, plain], set(), source_ids=["s-b"]).id == "o"
    assert reading_router.pick_lead([newer, older], set(), source_ids=["s-b", "s-x"]).id == "n"
    assert reading_router.pick_lead([newer, older, plain], set()).id == "p"
    assert reading_router.pick_lead([newer, plain], set(), source_ids=["s-none"]).id == "p"


def learned(profile_weights=None, **kwargs):
    return SimpleNamespace(
        interests=[], muted=kwargs.get("muted", []), weights=profile_weights or {}
    )


def seen(title, topics=(), *, hours=24, key=None, **extra):
    """An article the owner read, opened or saved some hours ago."""
    when = utcnow() - timedelta(hours=hours)
    values = {
        "title": title,
        "topics": list(topics),
        "story_key": key or title,
        "published_at": when - timedelta(hours=3),
        "read_at": when,
    }
    return article(**(values | extra))


def candidate(title, topics=(), *, hours=3, key=None, **extra):
    values = {
        "title": title,
        "topics": list(topics),
        "story_key": key or title,
        "published_at": utcnow() - timedelta(hours=hours),
    }
    return [article(**(values | extra))]


def test_learning_responds_after_a_few_articles():
    seen_article = article(section="Energie", topics=["netcongestie"])
    weights = {}
    for _ in range(3):
        weights = score.learn(weights, seen_article, "read")
    now = utcnow()
    profile = SimpleNamespace(interests=[], muted=[], weights=weights)
    ranking = score.score_story([seen_article], profile, set(), now)
    assert "Van een bron die je vaak leest" in ranking["reasons"]
    assert ranking["score"] > score.score_story([seen_article], None, set(), now)["score"]


def test_recommend_needs_history_and_a_real_match():
    now = utcnow()
    profile = learned()
    candidates = [candidate("Netcongestie remt woningbouw", ["energie"])]
    assert score.recommend_stories(candidates, [], profile, set(), now) == []
    unrelated = [seen("Voetbalclub wint beker", ["voetbal"])]
    assert score.recommend_stories(candidates, unrelated, profile, set(), now) == []
    # Een enkel los titelwoord is te weinig; er wordt niets aangevuld.
    weak = [seen("Woningbouw stokt", [])]
    assert score.recommend_stories(candidates, weak, profile, set(), now) == []


def test_recommend_matches_topics_and_names_the_reason():
    now = utcnow()
    history = [
        seen("Stroomnet raakt vol", ["energie", "netcongestie"]),
        seen("Voetbalclub wint beker", ["voetbal"], hours=40),
    ]
    near = candidate("Nieuwe plannen tegen netcongestie", ["energie", "netcongestie"])
    other = candidate("Kabinet praat over begroting", ["begroting"])
    picks = score.recommend_stories([other, near], history, learned(), set(), now)
    assert len(picks) == 1
    assert picks[0]["articles"] is near
    assert picks[0]["reason"] == "Sluit aan bij: «Stroomnet raakt vol»"
    topic_only = candidate("Zonnepanelen op elk dak", ["energie", "zonnepanelen"], hours=2)
    picks = score.recommend_stories([topic_only], history, learned(), set(), now)
    assert picks[0]["reason"] == "Omdat je eerder las over energie"
    two_topics = candidate("Netbeheerders slaan alarm", ["energie", "netcongestie"])
    history = [
        seen("Een artikel", ["energie"], key="e1"),
        seen("Een ander artikel", ["netcongestie"], key="e2"),
    ]
    picks = score.recommend_stories([two_topics], history, learned(), set(), now)
    assert picks[0]["reason"] == "Omdat je eerder las over energie en netcongestie"


def test_recommend_weighs_saved_opened_and_recent():
    now = utcnow()
    topics_a, topics_b = ["klimaat"], ["wonen"]
    history = [
        seen("Ouder klimaatartikel", topics_a, hours=70, key="oud"),
        seen("Recent woonartikel", topics_b, hours=2, key="recent"),
    ]
    klimaat = candidate("Klimaatplan vertraagd", ["klimaat"], key="k")
    wonen = candidate("Woningnood neemt toe", ["wonen"], key="w")
    picks = score.recommend_stories([klimaat, wonen], history, learned(), set(), now)
    assert [p["articles"] for p in picks] == [wonen, klimaat]
    two_hours = now - timedelta(hours=2)
    huren = ["wonen", "huren"]
    both = candidate("Huurprijzen stijgen", huren, key="h")
    opened = [seen("Geopend", huren, key="o", read_at=None, opened_at=two_hours)]
    saved = [seen("Bewaard", huren, key="s", read_at=None, saved_at=two_hours)]
    read = [seen("Gelezen", huren, key="r", hours=2)]
    scores = {
        name: score.recommend_stories([both], rows, learned(), set(), now)[0]["score"]
        for name, rows in (("opened", opened), ("read", read), ("saved", saved))
    }
    assert scores["opened"] < scores["read"] < scores["saved"]
    # Een enkel onderwerp van alleen een geopend artikel is nog geen leesmatch.
    assert score.recommend_stories([wonen], opened, learned(), set(), now) == []


def test_recommend_excludes_read_opened_saved_hidden_muted_old_and_same_story():
    now = utcnow()
    history = [seen("Stroomnet raakt vol", ["energie", "netcongestie"], key="gelezen")]
    ok = candidate("Plan tegen netcongestie", ["energie"], key="ok")
    excluded = [
        candidate("Gelezen netcongestie", ["energie"], key="g", read_at=now),
        candidate("Geopend netcongestie", ["energie"], key="o", opened_at=now),
        candidate("Bewaard netcongestie", ["energie"], key="s", saved_at=now),
        candidate("Verborgen netcongestie", ["energie"], key="h", hidden_at=now),
        candidate("Oud netcongestie", ["energie"], key="oud", hours=80),
        candidate("Zelfde verhaal netcongestie", ["energie"], key="gelezen"),
        candidate("Voetbal en netcongestie", ["energie"], key="m"),
    ]
    profile = learned(muted=["voetbal"])
    picks = score.recommend_stories([*excluded, ok], history, profile, set(), now)
    assert [p["articles"] for p in picks] == [ok]
    hidden_history = [
        seen("Stroomnet raakt vol", ["energie"], key="x", hidden_at=now),
        seen("Oud nieuws over energie", ["energie"], key="y", hours=24 * 40),
    ]
    assert score.recommend_stories([ok], hidden_history, learned(), set(), now) == []


def test_recommend_orders_fades_and_limits_to_five():
    now = utcnow()
    history = [seen("Stroomnet raakt vol", ["energie"])]
    stories = [
        candidate(f"Energiebericht {number}", ["energie"], hours=1 + number * 2, key=f"e{number}")
        for number in range(8)
    ]
    picks = score.recommend_stories(stories, history, learned(), set(), now)
    assert len(picks) == 5
    scores = [p["score"] for p in picks]
    assert scores == sorted(scores, reverse=True)
    assert picks[0]["articles"] is stories[0]
    support = score.recommend_stories(
        [stories[0]], history, learned({"topic:energie": 2.0, "source:s1": 2.0}), set(), now
    )[0]["score"]
    assert support > picks[0]["score"]
    # Zonder match helpt een geleerde voorkeur niet.
    none = [candidate("Iets heel anders", ["koken"])]
    assert score.recommend_stories(none, history, learned({"topic:koken": 4.0}), set(), now) == []


def test_history_topics_lists_what_the_owner_reads():
    now = utcnow()
    history = [
        seen("Stroomnet raakt vol", ["energie", "netcongestie"], key="1"),
        seen("Zon op dak", ["energie"], key="2"),
        seen("Beker voor club", ["voetbal"], key="3", hours=24 * 5),
        seen("Algemeen bericht", ["binnenland", "nieuws"], key="4"),
    ]
    assert score.history_topics(history, now)[:2] == ["energie", "netcongestie"]
    assert "binnenland" not in score.history_topics(history, now)
    assert len(score.history_topics(history, now, limit=1)) == 1


def mark(client, article_id, action):
    response = client.post(
        f"/api/reading/articles/{article_id}/state", json={"action": action}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_recommendations_endpoint_for_an_empty_history(client, login):
    assert client.get("/api/reading/recommendations").status_code == 401
    login()
    with SessionLocal() as db:
        insert_story(db, "n", "Netcongestie remt woningbouw", topics=["energie"])
    data = client.get("/api/reading/recommendations").json()
    assert data == {"items": [], "based_on": 0, "topics": []}


def test_recommendations_endpoint_follows_what_was_read(client, login):
    login()
    with SessionLocal() as db:
        gelezen = insert_story(
            db, "g", "Stroomnet raakt vol door netcongestie", topics=["energie", "netcongestie"],
            hours=30,
        )[0].id
        insert_story(db, "n1", "Plan tegen netcongestie in Utrecht", topics=["energie"], hours=2)
        insert_story(db, "n2", "Zonnepanelen en het stroomnet", topics=["energie"], hours=5,
                     sources=("NOS Nieuws", "AD"))
        insert_story(db, "x", "Recept voor pompoensoep", topics=["koken"], hours=1)
        insert_story(db, "m", "Voetbal en energie", topics=["energie"], hours=1)
        insert_story(db, "v", "Verborgen netcongestie", topics=["energie"], hours=1,
                     hidden_at=utcnow())
        insert_story(db, "r", "Al gelezen netcongestie", topics=["energie"], hours=1,
                     read_at=utcnow())
        db.add(ReadingProfile(user_id=OWNER, interests=[], muted=["voetbal"], weights={}))
        db.commit()
    mark(client, gelezen, "read")
    data = client.get("/api/reading/recommendations").json()
    assert data["based_on"] == 2  # het gelezen artikel en het al gelezen artikel
    assert data["topics"][0] == "energie"
    titles = [item["title"] for item in data["items"]]
    assert set(titles) == {"Plan tegen netcongestie in Utrecht", "Zonnepanelen en het stroomnet"}
    assert titles[0] == "Plan tegen netcongestie in Utrecht"  # nieuwer
    for item in data["items"]:
        reason = item["recommendation_reason"]
        assert reason.startswith(("Omdat je eerder las over", "Sluit aan bij"))
        assert item["read"] is False and item["hidden"] is False
        assert {"id", "title", "source_name", "published_at", "sources", "version"} <= set(item)
    # Eenmaal geopend of gemarkeerd verdwijnt een voorstel.
    mark(client, data["items"][0]["id"], "open")
    after = client.get("/api/reading/recommendations").json()
    assert [i["title"] for i in after["items"]] == ["Zonnepanelen en het stroomnet"]
    assert after["based_on"] == 3
    mark(client, after["items"][0]["id"], "save")
    assert client.get("/api/reading/recommendations").json()["items"] == []


def test_recommendations_are_private_per_user(client, login):
    login()
    with SessionLocal() as db:
        db.add(
            User(
                id="ander",
                email="ander@voorbeeld.nl",
                name="Ander",
                password_hash=hasher.hash("een-ander-wachtwoord"),
                is_active=True,
            )
        )
        db.commit()
        insert_story(db, "a", "Netcongestie in de stad", topics=["energie", "netcongestie"],
                     hours=30, user_id="ander", read_at=utcnow())
        insert_story(db, "b", "Nog meer netcongestie", topics=["energie"], hours=2, user_id="ander")
        insert_story(db, "c", "Netcongestie in het land", topics=["energie"], hours=2)
    # Wat een ander las, geeft de eigenaar geen voorstellen en omgekeerd.
    assert client.get("/api/reading/recommendations").json() == {
        "items": [], "based_on": 0, "topics": [],
    }
    client.post("/api/auth/logout", headers=ORIGIN)
    client.cookies.clear()
    login(email="ander@voorbeeld.nl", password="een-ander-wachtwoord")
    data = client.get("/api/reading/recommendations").json()
    assert [i["title"] for i in data["items"]] == ["Nog meer netcongestie"]
    assert data["based_on"] == 1
