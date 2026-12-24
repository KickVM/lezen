"""Lezen: feed parsing, SSRF protection, dedupe into stories, ranking, actions and scoping.

All feeds, newsletters and addresses here are made up (example.* domains).
"""

import json
from collections import Counter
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
    publishers,
    score,
    teletext,
    text,
)
from app.reading import router as reading_router
from app.reading.fulltext import body_context
from app.reading.models import ReadingArticle, ReadingProfile, ReadingSource
from app.reading.security import seal
from app.reading.store import FUTURE, aware, cleanup, store_items
from app.users.models import AuditLog, User, utcnow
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


def test_feed_links_relative_atom_self_and_broken_items():
    """B07/B08: relative RSS links, Atom entries with only self or an enclosure, one broken
    item between good ones and an unknown encoding."""
    rss = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Voorbeeldblog</title>
  <item><title>Relatief artikel</title><link>/2026/12/relatief</link></item>
  <item><title>Kapot adres</title><link>http://[kapot/artikel</link></item>
  <item><title>Gewoon artikel</title><link>https://blog.example.org/gewoon</link></item>
</channel></rss>"""
    items = feeds.parse(rss, "https://blog.example.org/feed.xml")["items"]
    assert [item["url"] for item in items] == [
        "https://blog.example.org/2026/12/relatief", "https://blog.example.org/gewoon",
    ]
    atom = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Weekblad</title>
  <entry><title>Alleen self</title><id>urn:1</id>
    <link rel="self" href="https://weekblad.example.com/feed/1.xml"/>
    <link rel="enclosure" type="audio/mpeg" href="https://weekblad.example.com/1.mp3"/></entry>
  <entry><title>Relatieve pagina</title><id>urn:2</id>
    <link rel="self" href="https://weekblad.example.com/feed/2.xml"/>
    <link rel="alternate" type="text/html" href="/a/twee"/></entry>
</feed>"""
    items = feeds.parse(atom, "https://weekblad.example.com/feed.xml")["items"]
    assert [item["url"] for item in items] == ["https://weekblad.example.com/a/twee"]
    odd = (b'<?xml version="1.0" encoding="x-onbekend"?><rss version="2.0"><channel>'
           b"<title>Vreemd</title><item><title>Toch leesbaar</title>"
           b"<link>https://vreemd.example/a</link></item></channel></rss>")
    assert feeds.parse(odd)["items"][0]["url"] == "https://vreemd.example/a"
    page = (b'<html><head><link rel="alternate" type="application/rss+xml" href="http://[kapot">'
            b'<link rel="alternate" type="application/rss+xml" href="/feed.xml"></head></html>')
    assert [c["url"] for c in feeds.alternates(page, "https://site.example.org/")] == [
        "https://site.example.org/feed.xml",
    ]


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


def test_titles_naming_two_different_places_are_two_stories():
    """B11: the same accident in Zwolle and in Breda stays apart; one city stays together."""
    zwolle = "Trein botst op auto bij overweg in Zwolle, bestuurder gewond"
    breda = "Trein botst op auto bij overweg in Breda, bestuurder gewond"
    later = "Bestuurder gewond nadat trein op auto botst bij overweg in Zwolle"
    assert text.title_places(zwolle) == {"zwolle"}
    assert text.title_places("Brand in Den Haag verwoest woning") == {"den haag"}
    assert text.title_places("Kabinet in de problemen") == set()
    assert not text.same_story(
        text.title_tokens(zwolle), text.title_tokens(breda),
        text.title_places(zwolle), text.title_places(breda),
    )
    assert text.same_story(
        text.title_tokens(zwolle), text.title_tokens(later),
        text.title_places(zwolle), text.title_places(later),
    )
    # Told differently, with a district on one side: still one story.
    city = "Man aangehouden na schot op stadsbus in Amsterdam"
    district = "Jongen aangehouden na schot op stadsbus in Nieuw-West"
    assert text.same_story(
        text.title_tokens(city), text.title_tokens(district),
        text.title_places(city), text.title_places(district),
    )
    # A place on one side only, or the same place spelled longer, is no conflict.
    assert not text.places_conflict({"amsterdam"}, set())
    assert not text.places_conflict({"amsterdam"}, {"amsterdamse"})

    now = utcnow()
    with SessionLocal() as db:
        source = db.get(ReadingSource, insert_source(db, "Regio"))
        items = [
            {"url": f"https://regio.example/{n}", "title": title, "published_at": now}
            for n, title in enumerate((zwolle, breda, later))
        ]
        store_items(db, source, items, now)
        db.commit()
        keys = {row.title: row.story_key for row in db.scalars(select(ReadingArticle))}
    assert keys[zwolle] == keys[later] != keys[breda]


def test_a_new_title_joins_the_best_matching_story_not_the_first():
    from app.reading.store import Recent

    now = utcnow()
    recent = Recent.__new__(Recent)
    recent.items = []
    # Added last, so first in the list: the loose match used to win just by being newest.
    recent.add("close", text.title_tokens("Kabinet presenteert plannen sociale woningbouw "
                                          "huurders Utrecht"), now - timedelta(hours=2))
    recent.add("loose", text.title_tokens("Kabinet presenteert plannen defensie marine"),
               now - timedelta(hours=1))
    tokens = text.title_tokens("Kabinet presenteert plannen sociale woningbouw huurders")
    assert recent.story(tokens, now) == "close"
    # Equal matches: the newest story wins.
    recent.add("twin", text.title_tokens("Kabinet presenteert plannen sociale woningbouw "
                                         "huurders Utrecht"), now)
    assert recent.story(tokens, now) == "twin"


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
    assert "Jansen" in top["title"] and "Groot verhaal: 3 bronnen" in top["reasons"]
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


def test_opening_an_alternative_marks_the_story_and_learns_topics(client, login, fake_web):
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
        assert weights
        assert all(key.startswith("topic:") for key in weights)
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
    assert "section:economie" not in weights
    assert weights and max(weights.values()) == pytest.approx(0.5)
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
    assert less.status_code == 422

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
                # Relative to now: newsletters older than 30 days are skipped.
                "received_at": (utcnow() - timedelta(hours=2)).isoformat(),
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
    assert weights == {"topic:klimaat": 0.35}
    profile.weights = {
        "source:s1": 3.0, "section:opinie": 2.0,
        "less:source:s1": -3.0, "less:section:opinie": -2.0,
    }
    assert score.score_story([article(section="Opinie")], profile, set(), now) == plain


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


def test_tech_policy_press_catalog_can_be_enabled(client, login):
    login()
    key = "tech-policy-press"
    listing = client.get("/api/reading/sources").json()
    entry = next(item for item in listing["catalog"] if item["key"] == key)
    assert entry == {
        "key": key,
        "publisher": "Tech Policy Press",
        "name": "Tech Policy Press",
        "feed_url": "https://techpolicy.press/rss/feed.xml",
        "site_url": "https://www.techpolicy.press",
        "section": "Internationaal technologiebeleid",
        "subscribed": False,
        "kind": catalog.FEED,
        "language": "en",
        "added": False,
    }
    assert catalog.publisher_name("Eigen naam", url=entry["site_url"]) == entry["publisher"]
    adapter = publishers.for_url(entry["site_url"])
    assert adapter.catalog == (key,) and not adapter.paid and not adapter.browser_only
    source = add(client, key, enabled=False)
    assert source["enabled"] is False
    response = client.patch(
        f"/api/reading/sources/{source['id']}",
        json={"enabled": True, "version": source["version"]},
        headers=ORIGIN,
    )
    assert response.status_code == 200 and response.json()["enabled"] is True
    # B06: a name of only spaces is refused instead of saved empty.
    blank = client.patch(
        f"/api/reading/sources/{source['id']}",
        json={"name": "   ", "version": response.json()["version"]},
        headers=ORIGIN,
    )
    assert blank.status_code == 422 and "naam" in blank.json()["detail"]


def test_tech_policy_press_import_limits_large_feed_and_uses_sparse_window(
    client, login, monkeypatch
):
    login()
    source = add(client, "tech-policy-press")
    recent = [
        ("Municipal library adopts open source software", 18),
        ("Regulators review satellite licensing", 72),
        ("Schools debate biometric attendance systems", 94),
    ]
    items = [
        {
            "title": title,
            "url": f"https://example.org/article/{index}",
            "date": now_rfc(age),
        }
        for index, (title, age) in enumerate(recent)
    ]
    for index in range(len(items), 4200):
        items.append({
            "title": f"Archive example {index}",
            "url": f"https://example.org/article/{index}",
            "date": now_rfc(100 if index < 121 else 90 * 24),
        })
    payload = rss("Voorbeeldfeed", items)
    assert len(payload) < net.MAX_BYTES

    def download(url, **kwargs):
        assert url == source["feed_url"]
        return net.Page(url, payload, "text/xml", None, None)

    monkeypatch.setattr(net, "download", download)
    response = client.post("/api/reading/refresh", headers=ORIGIN)
    assert response.status_code == 200
    assert response.json() == {"articles": 120, "sources": 1, "failed": 0}
    with SessionLocal() as db:
        urls = set(db.scalars(select(ReadingArticle.url).where(
            ReadingArticle.source_id == source["id"]
        )))
    assert urls == {item["url"] for item in items[:120]}
    assert set(foryou(client)) == {title for title, _ in recent}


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
    # B13: page 104 briefly unreachable, then back: still one article, title corrected.
    full_104 = pages["104"]
    pages["104"] = b"geen json"

    def again():
        with SessionLocal() as db:
            db.execute(update(ReadingSource).values(last_fetch_at=None))
            db.commit()
        return client.post("/api/reading/refresh", headers=ORIGIN).json()["articles"]

    assert again() == 0
    with SessionLocal() as db:
        stored = db.scalar(select(ReadingArticle.title).where(
            ReadingArticle.url == "https://nos.nl/teletekst#104"))
    assert stored == "Nieuwe brug over het IJ gaat open"  # not replaced by the index headline
    pages["104"] = full_104
    assert again() == 0
    with SessionLocal() as db:
        titles = [row.title for row in db.scalars(select(ReadingArticle).where(
            ReadingArticle.url == "https://nos.nl/teletekst#104"))]
    assert titles == ["Nieuwe brug over het IJ gaat open"]
    # A new story on the same page number (new index headline) is a new article.
    pages["101"] = pages["101"].replace(b"Brug over het IJ gaat open", b"Ander nieuws op 104 ..")
    pages["104"] = teletext_page(["  NOS Teletekst 104 ", " Ander nieuws op pagina 104", " Tekst."])
    assert again() == 1


def test_teletext_article_saved_under_the_old_identity_is_taken_over():
    """B13 migration: an article stored with the full page headline as key is reused."""
    import hashlib

    now = utcnow()
    with SessionLocal() as db:
        source = db.get(ReadingSource, insert_source(db, "NOS Teletekst"))
        legacy = "teletekst:104:nieuwe brug over het ij gaat open"
        db.add(ReadingArticle(
            user_id=OWNER, source_id=source.id, source_name="NOS Teletekst",
            url="https://nos.nl/teletekst#104",
            url_hash=hashlib.sha256(legacy.encode()).hexdigest(),
            title="Nieuwe brug over het IJ gaat open", story_key="brug", published_at=now,
            fetched_at=now, read_at=now,
        ))
        db.commit()
        item = {
            "url": "https://nos.nl/teletekst#104", "title": "Nieuwe brug over het IJ gaat open",
            "key": "teletekst:104:brug over het ij gaat open", "legacy_key": legacy,
            "published_at": now, "position": 0,
        }
        assert store_items(db, source, [item], now) == 0
        db.commit()
        rows = db.scalars(select(ReadingArticle)).all()
        assert len(rows) == 1 and rows[0].read_at is not None
        assert rows[0].url_hash == hashlib.sha256(item["key"].encode()).hexdigest()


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
    assert binnenland_items[0]["source_name"] == "NOS"
    assert [s["name"] for s in binnenland_items[0]["sources"]] == ["NOS"]
    combined = client.get(
        f"/api/reading/articles?view=sources&source_id={nos['id']}&source_id={binnenland['id']}"
    ).json()["items"]
    assert sum(item["url"] == shared_url for item in combined) == 1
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
    assert latest[0]["source_name"] == "NOS"
    assert latest[0]["published_at"] > latest[1]["published_at"]
    assert {s["name"] for s in latest[0]["sources"]} == {FD, "NOS"}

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
    # R13: a muted word only in the intro of the second article also counts.
    second = rate([
        article(title="Uitslagen van het weekend", summary="Alle scores op een rij."),
        article(source_id="s2", source_name="Ander", title="Uitslagen van het weekend",
                summary="Ook het voetbal leverde verrassingen op."),
    ])
    assert second["muted"] is True
    # A muted or interesting word that is the name of an own source does not count.
    named = SimpleNamespace(interests=[], muted=["ander"], weights={})
    assert rate([article(), article(source_id="s2", source_name="Ander")],
                profile=named)["muted"] is False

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
    # B14: a closing quote or bracket stays with its sentence.
    assert teletext.sentences(
        'De minister zei: "Dit is onaanvaardbaar." Het debat gaat door (tot vanavond.) Morgen '
        "volgt een stemming."
    ) == [
        'De minister zei: "Dit is onaanvaardbaar."',
        "Het debat gaat door (tot vanavond.)",
        "Morgen volgt een stemming.",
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


def test_read_story_leaves_the_feeds_and_appears_in_read(client, login):
    login()
    with SessionLocal() as db:
        insert_story(db, "gelezen", "Gelezen verhaal", hours=1, read_at=utcnow())
        insert_story(db, "bewaard", "Bewaard en gelezen", hours=2, read_at=utcnow(),
                     saved_at=utcnow())
        insert_story(db, "nieuw", "Nog ongelezen verhaal", hours=3)

    def titles(query):
        response = client.get(f"/api/reading/articles?{query}")
        assert response.status_code == 200, response.text
        return {i["title"] for i in response.json()["items"]}

    for query in ("view=foryou", "view=latest", "view=sources"):
        assert titles(query) == {"Nog ongelezen verhaal"}, query
    page = client.get("/api/reading/articles?view=latest").json()
    assert page["total"] == 1
    assert titles("view=read") == {"Gelezen verhaal", "Bewaard en gelezen"}
    assert titles("view=saved") == {"Bewaard en gelezen"}
    assert titles("view=teletext") >= {"Gelezen verhaal"}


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
    assert {s["name"] for s in items[0]["sources"]} == {"NOS", "AD"}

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
    for _ in range(6):
        weights = score.learn(weights, seen_article, "read")
    now = utcnow()
    profile = SimpleNamespace(interests=[], muted=[], weights=weights)
    ranking = score.score_story([seen_article], profile, set(), now)
    assert "Je leest vaak over netcongestie" in ranking["reasons"]
    assert ranking["score"] > score.score_story([seen_article], None, set(), now)["score"]


def test_one_loose_article_never_gives_a_reason_through_weights():
    now = utcnow()
    one = article(section="Energie", topics=["netcongestie"])
    for action in ("read", "save", "open"):
        weights = score.learn({}, one, action)
        profile = SimpleNamespace(interests=[], muted=[], weights=weights)
        assert score.score_story([one], profile, set(), now)["reasons"] == []


def test_generic_topics_are_not_learned_or_shown():
    now = utcnow()
    generic = article(topics=["nederland", "kabinet", "netcongestie"])
    weights = score.learn({}, generic, "save")
    assert "topic:nederland" not in weights and "topic:kabinet" not in weights
    assert "topic:netcongestie" in weights
    profile = SimpleNamespace(interests=[], muted=[], weights={"topic:kabinet": 3.0})
    news = [article(topics=["kabinet"])]
    assert score.score_story(news, profile, set(), now) == score.score_story(news, None, set(), now)
    topics = text.topics_for("Nederlandse regering krijgt kritiek op netcongestie", [])
    assert topics == ["kritiek", "netcongestie"]


def test_reading_patterns_need_a_repeated_pattern():
    now = utcnow()
    one = [seen("Gaza: hulp uit Nederland", ["gaza", "nederland"])]
    assert score.reading_patterns(one, now) == {}
    saved = [seen("Gaza nieuws", ["gaza"], read_at=None, saved_at=now)]
    assert score.reading_patterns(saved, now) == {}
    opened = [seen("Gaza nieuws", ["gaza"], read_at=None, opened_at=now)]
    assert score.reading_patterns(opened, now) == {}
    two_read = [
        seen("Stroomnet raakt vol", ["netcongestie", "energie"], key="a"),
        seen("Plan tegen files op het net", ["netcongestie"], key="b", hours=48),
    ]
    patterns = score.reading_patterns(two_read, now)
    assert set(patterns) == {"netcongestie"} and patterns["netcongestie"][1] == "netcongestie"

    def opened_stories(count):
        return [
            seen(f"Item {n}", ["netcongestie"], key=str(n), read_at=None, opened_at=now)
            for n in range(count)
        ]

    assert score.reading_patterns(opened_stories(2), now) == {}
    assert set(score.reading_patterns(opened_stories(3), now)) == {"netcongestie"}
    # Hetzelfde verhaal telt eenmaal; verborgen en oude artikelen tellen niet mee.
    same = [seen("A", ["netcongestie"], key="x"), seen("B", ["netcongestie"], key="x")]
    assert score.reading_patterns(same, now) == {}
    hidden = [two_read[0], seen("C", ["netcongestie"], key="c", hidden_at=now)]
    assert score.reading_patterns(hidden, now) == {}
    stale = [two_read[0], seen("D", ["netcongestie"], key="d", hours=24 * 40)]
    assert score.reading_patterns(stale, now) == {}


def test_reading_patterns_ignore_generic_and_common_terms_and_weigh_recency():
    now = utcnow()
    generic = [
        seen("Kabinet en regering", ["nederland", "kabinet", "binnenland"], key="a"),
        seen("Minister zegt volgens bronnen", ["nederland", "kabinet", "binnenland"], key="b"),
    ]
    assert score.reading_patterns(generic, now) == {}
    both = [
        seen("Een", ["netcongestie", "stroomnet"], key="a"),
        seen("Twee", ["netcongestie", "stroomnet"], key="b"),
    ]
    assert set(score.reading_patterns(both, now)) == {"netcongestie", "stroomnet"}
    skipped = score.reading_patterns(both, now, common_terms={"Stroomnet"})
    assert set(skipped) == {"netcongestie"}
    fresh = [
        seen("Een", ["klimaat"], key="a", hours=2),
        seen("Twee", ["klimaat"], key="b", hours=3),
    ]
    day = 24
    old = [
        seen("Een", ["klimaat"], key="a", hours=20 * day),
        seen("Twee", ["klimaat"], key="b", hours=21 * day),
    ]
    assert (
        score.reading_patterns(fresh, now)["klimaat"][0]
        > score.reading_patterns(old, now)["klimaat"][0]
    )


def test_common_terms_need_enough_stories_and_a_share_above_twelve_percent():
    def corpus(count, shared):
        return [
            candidate(f"Item {n}", ["wereldnieuws" if n < shared else f"uniek{n}"], key=str(n))
            for n in range(count)
        ]

    assert score.common_terms(corpus(19, 19)) == set()  # te weinig verhalen
    assert score.common_terms(corpus(20, 3)) == {"wereldnieuws"}  # 15%
    assert score.common_terms(corpus(20, 2)) == set()  # 10%


def test_pattern_bonus_is_calm_explained_and_respects_less_and_muted():
    now = utcnow()
    patterns = {"netcongestie": (2.0, "netcongestie"), "stroomnet": (1.0, "stroomnet")}
    story = candidate("Nieuws over het net", ["netcongestie"])
    plain = score.score_story(story, learned(), set(), now)
    boosted = score.score_story(story, learned(), set(), now, patterns=patterns)
    assert plain["reasons"] == []
    assert boosted["reasons"] == ["Omdat je vaker las over netcongestie"]
    assert boosted["score"] > plain["score"]
    both = candidate("Nieuws over het net", ["netcongestie", "stroomnet"])
    reasons = score.score_story(both, learned(), set(), now, patterns=patterns)["reasons"]
    assert reasons == ["Omdat je vaker las over netcongestie en stroomnet"]
    # Geen dubbele reden voor dezelfde term, ook niet met een geleerd onderwerpgewicht.
    weights = learned({"topic:netcongestie": 2.0})
    reasons = score.score_story(story, weights, set(), now, patterns=patterns)["reasons"]
    assert reasons == ["Omdat je vaker las over netcongestie"]
    # Minder hiervan en gedempte onderwerpen halen de bonus weg.
    less_weights = learned({"topic:netcongestie": -1.5})
    after_less = score.score_story(story, less_weights, set(), now, patterns=patterns)
    assert after_less["reasons"] == [] and after_less["score"] < boosted["score"]
    muted = score.score_story(story, learned(muted=["netcongestie"]), set(), now, patterns=patterns)
    assert muted["muted"] is True and muted["reasons"] == []
    # Een bonus blijft begrensd, ook bij een heel sterk patroon.
    strong = {"netcongestie": (50.0, "netcongestie")}
    capped = score.score_story(story, learned(), set(), now, patterns=strong)["score"]
    assert capped / plain["score"] < 1.0 + 1.7
    # Een verhaal dat al is gelezen of geopend krijgt geen voorstelbonus.
    touched = candidate("Nieuws over het net", ["netcongestie"], opened_at=now)
    assert score.score_story(touched, learned(), set(), now, patterns=patterns)["reasons"] == []


def mark(client, article_id, action):
    response = client.post(
        f"/api/reading/articles/{article_id}/state", json={"action": action}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return response.json()


def foryou(client):
    response = client.get("/api/reading/articles?view=foryou")
    assert response.status_code == 200, response.text
    return {item["title"]: item for item in response.json()["items"]}


def test_recommendations_endpoint_is_gone(client, login):
    login()
    assert client.get("/api/reading/recommendations").status_code == 404


def test_one_read_article_gives_no_suggestion_in_foryou(client, login):
    login()
    with SessionLocal() as db:
        insert_story(
            db, "g", "Gaza: Nederland stuurt hulp", topics=["gaza", "nederland"], hours=30,
            read_at=utcnow(),
        )
        insert_story(db, "n1", "Nieuwe plannen voor Gaza", topics=["gaza"], hours=2)
        insert_story(db, "n2", "Nederland wint wedstrijd", topics=["nederland"], hours=2)
    items = foryou(client)
    for item in items.values():
        assert not any(reason.startswith("Omdat je vaker las") for reason in item["reasons"])
    assert set(items) == {"Nieuwe plannen voor Gaza", "Nederland wint wedstrijd"}


def test_repeated_reading_gives_a_suggestion_in_foryou_until_less(client, login):
    login()
    with SessionLocal() as db:
        for key, title in (("a", "Stroomnet raakt vol"), ("b", "Files op het stroomnet")):
            insert_story(db, key, title, topics=["netcongestie"], hours=30, read_at=utcnow())
        insert_story(db, "n1", "Nieuw plan voor het net", topics=["netcongestie"], hours=2)
        insert_story(db, "n2", "Nog een plan voor het net", topics=["netcongestie"], hours=2)
        insert_story(db, "x", "Recept voor pompoensoep", topics=["koken"], hours=2)
    items = foryou(client)
    reason = "Omdat je vaker las over netcongestie"
    assert items["Nieuw plan voor het net"]["reasons"] == [reason]
    assert items["Recept voor pompoensoep"]["reasons"] == ["Licht nieuws of servicebericht"]
    assert items["Nieuw plan voor het net"]["score"] > items["Recept voor pompoensoep"]["score"]
    # Minder hiervan op dat onderwerp haalt bonus en reden direct weg.
    first = items["Nieuw plan voor het net"]
    response = client.post(
        f"/api/reading/articles/{first['id']}/less",
        json={"target": "topic", "topic": "netcongestie"},
        headers=ORIGIN,
    )
    assert response.status_code == 200, response.text
    after = foryou(client)
    assert after["Nog een plan voor het net"]["reasons"] == ["Minder over netcongestie"]
    assert "Nieuw plan voor het net" in after
    assert after["Nog een plan voor het net"]["score"] < items["Nog een plan voor het net"]["score"]


def test_gaza_feedback_prioritises_names_and_reorders_without_hiding(client, login):
    login()
    source = add(client, "nos")
    title = "Bewakers houden toegang tot grenspost in Gaza dicht"
    with SessionLocal() as db:
        insert_story(
            db, "g", title, source_id=source["id"], position=0,
            summary="De grenspost in Gaza blijft dicht na overleg met Israël.",
            topics=["buitenland", "bewakers", "toegang"],
        )
        insert_story(db, "x", "Ontruiming van bibliotheek", source_id=source["id"])
        insert_story(db, "y", "Rode Kruis stuurt hulp naar Gaza")
    initial = foryou(client)
    story = initial[title]
    assert next(iter(initial)) == title
    assert story["less_topics"][:2] == ["Gaza", "Israël"]
    assert "bewakers" not in story["less_topics"]
    path = f"/api/reading/articles/{story['id']}/less"
    assert client.post(path, json={"target": "topic", "topic": "bewakers"},
                       headers=ORIGIN).status_code == 422
    previous = story["score"]
    for index in range(5):
        response = client.post(
            path, json={"target": "topic", "topic": "Gaza", "version": story["version"]},
            headers=ORIGIN,
        )
        assert response.status_code == 200, response.text
        assert response.json()["article"]["hidden"] is False
        after = foryou(client)
        assert set(after) == set(initial)
        assert next(iter(after)) == "Ontruiming van bibliotheek"
        assert after["Rode Kruis stuurt hulp naar Gaza"]["score"] < initial[
            "Rode Kruis stuurt hulp naar Gaza"
        ]["score"]
        current = after[title]["score"]
        if index < 4:
            assert 0 < current < previous
            undo = response.json()["undo"]
        else:
            assert current == previous
            assert response.json()["undo"] is None
        previous = current
    for view in ("latest", f"sources&source_id={source['id']}"):
        items = client.get(f"/api/reading/articles?view={view}").json()["items"]
        item = next(item for item in items if item["id"] == story["id"])
        assert item["reasons"] == ["Minder over gaza"]

    response = client.post("/api/reading/profile/undo-less", json=undo, headers=ORIGIN)
    assert response.status_code == 200, response.text
    assert foryou(client)[title]["score"] > previous
    assert client.post("/api/reading/profile/undo-less", json=undo,
                       headers=ORIGIN).status_code == 409
    profile = response.json()
    assert next(item for item in profile["learned"] if item["key"] == "less:topic:gaza")[
        "weight"
    ] == -4.5
    response = client.post(
        "/api/reading/profile/forget",
        json={"key": "less:topic:gaza", "version": profile["version"]}, headers=ORIGIN,
    )
    assert response.status_code == 200, response.text
    assert next(iter(foryou(client))) == title


def test_less_story_applies_to_every_article_in_the_story(client, login):
    login()
    with SessionLocal() as db:
        insert_story(db, "x", "Nieuw akkoord over windmolens", sources=("Krant A", "Krant B"))
        insert_story(db, "y", "Beraad over windmolens")
    title = "Nieuw akkoord over windmolens"
    before = foryou(client)
    story = before[title]
    alternative = next(source for source in story["sources"] if source["article_id"] != story["id"])
    response = client.post(
        f"/api/reading/articles/{alternative['article_id']}/less",
        json={"target": "story"}, headers=ORIGIN,
    )
    assert response.status_code == 200, response.text
    assert response.json()["profile"]["learned"][0]["label"] == title
    after = foryou(client)
    assert after[title]["score"] < story["score"]
    assert "Minder van dit verhaal" in after[title]["reasons"]
    assert after["Beraad over windmolens"]["reasons"] == before["Beraad over windmolens"]["reasons"]


def test_foryou_prioritises_news_and_returns_only_the_recent_selection(client, login):
    login()
    source = add(client, "nos")
    gaza = "Staakt-het-vuren in Gaza gaat in"
    teletext_headline = "Overstroming treft stad"
    hard = "Kabinet presenteert begroting"
    everyday = "Dorpshuis opent zijn deuren"
    reduced = "Inflatie loopt op"
    older = "Parlement keurt voorstel goed"
    lifestyle = "7 tips voor een mooi balkon"
    too_old = "Regering kondigt noodmaatregelen aan"
    with SessionLocal() as db:
        insert_story(
            db, "gaza", gaza, sources=[f"Voorbeeldkrant {i}" for i in range(5)], hours=5,
        )
        insert_story(db, "tt", teletext_headline, section="Teletekst", position=0, hours=2.5)
        insert_story(db, "hard", hard, hours=2.5)
        insert_story(db, "everyday", everyday, hours=3)
        insert_story(db, "reduced", reduced, hours=5, topics=["inflatie"])
        insert_story(db, "older", older, hours=31)
        insert_story(db, "lifestyle", lifestyle, section="Lifestyle", hours=1)
        insert_story(db, "too-old", too_old, hours=38, source_id=source["id"])
        # A publisher that posts regularly keeps the 36-hour window.
        for i in range(20):
            insert_story(db, f"older-{i}", f"Oud bericht {i}", hours=40, source_id=source["id"],
                         hidden_at=utcnow())
        db.add(ReadingProfile(user_id=OWNER, weights={"less:topic:inflatie": -1.5}))
        db.commit()

    selected = foryou(client)
    assert list(selected) == [gaza, teletext_headline, hard, everyday, reduced, older, lifestyle]
    assert selected[gaza]["reasons"][0] == "Groot verhaal: 5 bronnen"
    assert len(selected[gaza]["sources"]) == 5
    assert selected[teletext_headline]["reasons"][0] == "Op NOS Teletekst"
    assert selected[hard]["reasons"] == ["Hard nieuws"]
    assert selected[reduced]["reasons"][0] == "Minder over inflatie"
    assert "Licht nieuws of servicebericht" in selected[lifestyle]["reasons"]

    with SessionLocal() as db:
        for i in range(200):
            insert_story(db, f"item-{i}", f"Bericht {i}", hours=18, source_id=source["id"])
    response = client.get("/api/reading/articles?view=foryou").json()
    assert response["total"] == len(response["items"])
    assert response["total"] <= reading_router.FOR_YOU_LIMIT
    assert sum(item["source_name"] == "NOS" for item in response["items"]) == 10
    assert response["items"][0]["title"] == gaza
    assert len({item["story_key"] for item in response["items"]}) == response["total"]
    offset = reading_router.FOR_YOU_LIMIT
    assert client.get(f"/api/reading/articles?view=foryou&offset={offset}").json()["items"] == []
    for view in ("latest", f"sources&source_id={source['id']}"):
        response = client.get(f"/api/reading/articles?view={view}&limit=1").json()
        assert response["total"] >= 201
        response = client.get(
            f"/api/reading/articles?view={view}&offset={response['total'] - 1}&limit=1"
        ).json()
        assert response["items"][0]["title"] == too_old


def test_news_weight_outweighs_learned_affinity_but_explicit_interests_can_change_it():
    now = utcnow()
    major = [
        article(source_name=f"Krant {i}", published_at=now - timedelta(hours=7))
        for i in range(5)
    ]
    local = candidate(
        "Gemeenteraad bespreekt plan voor windmolens en natuur", ["windmolens"], hours=1,
        section="Politiek", position=0,
    )
    weights = {"source:s1": 5, "section:politiek": 5, "topic:windmolens": 5}
    profile = learned(weights)
    major_score = score.score_story(major, profile, set(), now)["score"]
    assert score.score_story(local, profile, set(), now)["score"] < major_score
    profile.interests = ["windmolens", "natuur"]
    assert score.score_story(local, profile, set(), now)["score"] > major_score


def test_migration_restores_stories_hidden_by_less(test_db):
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory

    revision = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("0002_less_reduces")
    now = utcnow()
    with SessionLocal() as db:
        restored = insert_story(
            db, "less", "Grensoverleg over Gaza", sources=("Krant A", "Krant B"), hidden_at=now,
        )
        hidden = insert_story(db, "hide", "Verslag uit de haven", hidden_at=now)[0]
        db.add(ReadingProfile(user_id=OWNER, weights={"topic:gaza": -3, "topic:boeken": 1.2}))
        for action, target, delay in (
            ("less", restored[1], 1),
            ("hide", hidden, 1),
            ("less", hidden, 2),
        ):
            db.add(AuditLog(
                user_id=OWNER, action=f"reading.article_{action}", target_id=target.id,
                created_at=now + timedelta(seconds=delay),
            ))
        db.commit()
    with test_db.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        revision.module.upgrade()
    with SessionLocal() as db:
        rows = db.scalars(select(ReadingArticle)).all()
        assert {row.story_key for row in rows if row.hidden_at} == {"hide"}
        profile = db.scalar(select(ReadingProfile))
        assert profile.weights == {
            "less:topic:gaza": -3, "topic:boeken": 1.2, "less:story:less": -1.5,
        }
        assert min(row.version for row in rows if row.story_key == "less") == 2


def test_session_device_is_the_only_migration_head():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    assert scripts.get_heads() == ["0006_session_device"]
    assert scripts.get_revision("0006_session_device").down_revision == "0005_widget_tokens"
    assert scripts.get_revision("0005_widget_tokens").down_revision == "0004_source_always_show"
    assert scripts.get_revision("0004_source_always_show").down_revision == "0003_story_sport"
    assert scripts.get_revision("0003_story_sport").down_revision == "0002_less_reduces"


def test_three_opened_articles_make_a_pattern_in_foryou(client, login):
    login()
    with SessionLocal() as db:
        for number in range(3):
            insert_story(
                db, f"o{number}", f"Bericht {number} over woningnood", topics=["woningnood"],
                hours=30, opened_at=utcnow(),
            )
        insert_story(db, "n", "Weer meer woningnood", topics=["woningnood"], hours=2)
    items = foryou(client)
    assert items["Weer meer woningnood"]["reasons"] == ["Omdat je vaker las over woningnood"]


def test_common_subjects_in_the_recent_stories_are_ignored_in_foryou(client, login):
    login()
    with SessionLocal() as db:
        for key in ("a", "b"):
            insert_story(
                db, key, f"Gelezen {key}", topics=["wereldnieuws", "netcongestie"], hours=30,
                read_at=utcnow(),
            )
        for number in range(22):  # meer dan 12% van de recente verhalen noemt wereldnieuws
            topics = ["wereldnieuws"] if number < 4 else [f"onderwerp{number}"]
            insert_story(db, f"c{number}", f"Verhaal {number}", topics=topics, hours=2,
                         sources=(f"Voorbeeldkrant {number % 3}",))
        insert_story(db, "n", "Nieuw over het net", topics=["netcongestie"], hours=2)
    items = foryou(client)
    assert items["Verhaal 0"]["reasons"] == []
    assert items["Nieuw over het net"]["reasons"] == ["Omdat je vaker las over netcongestie"]


def test_patterns_are_private_per_user(client, login):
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
        for key in ("a", "b"):
            insert_story(db, key, f"Netcongestie {key}", topics=["netcongestie"], hours=30,
                         user_id="ander", read_at=utcnow())
        insert_story(db, "c", "Netcongestie in het land", topics=["netcongestie"], hours=2)
    assert foryou(client)["Netcongestie in het land"]["reasons"] == []


# ---------- Newspapers that open in their own app (DPG Media, Financial Times) ----------

VK = "https://www.volkskrant.nl/nieuws-achtergrond/voorbeeld~b1/"
NOS = "https://nos.nl/artikel/1-voorbeeld"
FD_URL = "https://fd.nl/politiek/1-voorbeeld"
FT_URL = "https://www.ft.com/content/voorbeeld"


def link(source_id, name, url, **values):
    return article(id=name, source_id=source_id, source_name=name, url=url, **values)


def test_pick_lead_prefers_a_newspaper_that_reads_in_lezen():
    vk = link("s-vk", "de Volkskrant", VK, position=0, body_status=None)
    nos = link("s-nos", "NOS", NOS, position=9, body_status=None)
    fd = link("s-fd", "FD", FD_URL, position=9, body_status=None)
    ft = link("s-ft", "FT", FT_URL, position=0, body_status="blocked")
    pick = reading_router.pick_lead
    # Subscription and position do not outweigh a paper that opens in the app.
    assert pick([vk, nos], {"s-vk"}).id == "NOS"
    assert pick([ft, nos], {"s-ft"}).id == "NOS"
    assert pick([vk, fd], {"s-vk", "s-fd"}).id == "FD"
    # Among readable papers the old order applies: subscription first.
    assert pick([nos, fd], {"s-fd"}).id == "FD"
    # Only external: the Volkskrant leads, and opens externally.
    assert pick([vk], {"s-vk"}).id == "de Volkskrant"
    assert reading_router.opens_externally(pick([vk], set()))
    assert reading_router.opens_externally(pick([ft], set()))
    # A free Volkskrant article that Lezen fetched completely is readable in Lezen.
    free = link("s-vk", "de Volkskrant", VK, position=0, body_status="full")
    assert not reading_router.opens_externally(free)
    assert pick([free, nos], {"s-vk"}).id == "de Volkskrant"
    # With chosen sources that newspaper stays the lead ("Per krant").
    assert pick([vk, nos], {"s-vk"}, source_ids=["s-vk"]).id == "de Volkskrant"
    assert pick([vk, nos], {"s-vk"}, source_ids=["s-nos"]).id == "NOS"


def test_opens_externally_only_for_browser_only_publishers():
    check = reading_router.opens_externally
    assert check(link("a", "AD", "https://www.ad.nl/binnenland/x~a1/", body_status="teaser"))
    assert check(link("a", "AD", "https://www.ad.nl/binnenland/x~a1/", body_status=None))
    assert not check(link("a", "AD", "https://www.ad.nl/binnenland/x~a1/", body_status="full"))
    assert check(link("a", "FT", FT_URL, body_status=None))
    assert not check(link("a", "FT", FT_URL, body_status="full"))
    assert not check(link("a", "FD", FD_URL, body_status="login"))
    assert not check(link("a", "NOS", NOS, body_status="blocked"))
    assert not check(link("a", "Onbekend", "https://voorbeeld.nl/x", body_status=None))


def insert_links(db, key, title, entries, hours=1):
    """One story with one article per (name, url, values); returns the rows."""
    rows = []
    for name, url, values in entries:
        row = ReadingArticle(**{
            "user_id": OWNER,
            "source_name": name,
            "url": url,
            "url_hash": url,
            "title": title,
            "summary": f"Korte intro bij {title}.",
            "story_key": key,
            "position": 10,
            "published_at": utcnow() - timedelta(hours=hours),
            "topics": [],
            "also": [],
            "version": 1,
        } | values)
        db.add(row)
        rows.append(row)
    db.commit()
    return rows


def test_articles_carry_opens_externally_in_every_view(client, login):
    login()
    with SessionLocal() as db:
        vk_source = insert_source(db, "de Volkskrant", subscribed=True)
        nos_source = insert_source(db, "NOS")
        insert_links(db, "gedeeld", "Gedeeld verhaal", [
            ("de Volkskrant", VK, {"source_id": vk_source}),
            ("NOS", NOS, {"source_id": nos_source}),
        ])
        insert_links(db, "alleen-vk", "Alleen in de Volkskrant", [
            ("de Volkskrant", VK + "2", {"source_id": vk_source}),
            ("FT", FT_URL, {}),
        ], hours=2)
        insert_links(db, "gratis", "Gratis Volkskrantartikel", [
            ("de Volkskrant", VK + "3", {"source_id": vk_source, "body_status": "full"}),
            ("NOS", NOS + "3", {"source_id": nos_source}),
        ], hours=3)

    def by_title(items):
        return {item["title"]: item for item in items}

    def flags(item):
        return {s["name"]: s["opens_externally"] for s in item["sources"]}

    for view in ("foryou", "latest", "teletext"):
        response = client.get(f"/api/reading/articles?view={view}")
        assert response.status_code == 200, response.text
        items = by_title(response.json()["items"])
        shared = items["Gedeeld verhaal"]
        # The readable paper leads, although the Volkskrant is subscribed.
        if view != "latest":
            assert shared["source_name"] == "NOS" and shared["opens_externally"] is False
            assert [s["name"] for s in shared["sources"]] == ["NOS", "de Volkskrant"]
        assert flags(shared) == {"NOS": False, "de Volkskrant": True}
        free = items["Gratis Volkskrantartikel"]
        assert flags(free) == {"NOS": False, "de Volkskrant": False}
        if view != "latest":
            assert free["source_name"] == "de Volkskrant" and free["opens_externally"] is False
        only = items["Alleen in de Volkskrant"]
        assert flags(only) == {"de Volkskrant": True, "FT": True}
        assert only["opens_externally"] is True
        if view != "latest":
            assert only["source_name"] in {"de Volkskrant", "FT"}

    # "Per krant": the chosen paper stays the lead, every source carries its own flag.
    sources = client.get(
        f"/api/reading/articles?view=sources&source_id={vk_source}"
    ).json()["items"]
    shared = by_title(sources)["Gedeeld verhaal"]
    assert shared["source_name"] == "de Volkskrant" and shared["opens_externally"] is True
    assert flags(shared) == {"NOS": False, "de Volkskrant": True}
    assert shared["sources"][0]["name"] == "NOS"  # readable first, for the 'via' choice
    assert by_title(sources)["Gratis Volkskrantartikel"]["opens_externally"] is False
    other = client.get(
        f"/api/reading/articles?view=sources&source_id={nos_source}"
    ).json()["items"]
    assert by_title(other)["Gedeeld verhaal"]["source_name"] == "NOS"
    assert by_title(other)["Gedeeld verhaal"]["opens_externally"] is False


def test_reading_one_publisher_does_not_create_a_publisher_preference():
    now = utcnow()
    history = [
        seen(f"Zonnepanelen op dak {i}", [f"onderwerp-{i}", "Voorbeelddagblad"],
             source_name="Voorbeelddagblad", section="Binnenland")
        for i in range(20)
    ]
    weights = {"source:s1": 5, "section:binnenland": 5, "less:source:s1": -5}
    for item in history:
        weights = score.learn(weights, item, "read")
    assert weights["source:s1"] == 5 and weights["section:binnenland"] == 5
    assert "topic:voorbeelddagblad" not in weights
    patterns = score.reading_patterns(history, now)
    assert "voorbeelddagblad" not in patterns
    new_story = candidate(
        "Buurt opent speeltuin", source_name="Voorbeelddagblad", section="Binnenland",
    )
    assert score.score_story(new_story, learned(weights), set(), now, patterns=patterns) == (
        score.score_story(new_story, None, set(), now)
    )


def test_more_about_gaza_crosses_publishers_and_can_be_undone_and_forgotten(client, login):
    login()
    with SessionLocal() as db:
        source_id = insert_source(db, "Voorbeelddagblad")
        first = "Voorbeelddagblad meldt overleg in Gaza"
        second = "Rode Kruis brengt hulp naar Gaza"
        other = "Bibliotheek krijgt een nieuw dak"
        insert_story(
            db, "g1", first, sources=("Voorbeelddagblad",), source_id=source_id,
            summary="NOS en Voorbeelddagblad schrijven over Gaza en Israël.",
            topics=["Voorbeelddagblad", "NOS", "Gaza", "Israël"],
        )
        insert_story(db, "g2", second, sources=("Andere Nieuwsbron",))
        insert_story(db, "x", other, sources=("Voorbeelddagblad",), source_id=source_id)
    before = foryou(client)
    selected = before[first]
    assert selected["less_topics"][:2] == ["Gaza", "Israël"]
    assert not {"Voorbeelddagblad", "NOS"}.intersection(selected["less_topics"])
    path = f"/api/reading/articles/{selected['id']}/more"
    for target in ({"target": "topic", "topic": "NOS"}, {"target": "story"}, {"target": "section"}):
        assert client.post(path, json=target, headers=ORIGIN).status_code == 422

    previous = 0
    increments = []
    for _ in range(3):
        response = client.post(path, json={"target": "topic", "topic": "Gaza"}, headers=ORIGIN)
        assert response.status_code == 200, response.text
        undo = response.json()["undo"]
        increments.append(undo["current"] - previous)
        previous = undo["current"]
    assert increments[0] > increments[1] > increments[2] > 0
    after = foryou(client)
    assert before[first]["source_name"] != before[second]["source_name"]
    assert after[first]["score"] > before[first]["score"]
    assert after[second]["score"] > before[second]["score"]
    assert after[other]["score"] == pytest.approx(before[other]["score"], abs=0.0002)

    restored = client.post("/api/reading/profile/undo-more", json=undo, headers=ORIGIN)
    assert restored.status_code == 200
    assert foryou(client)[second]["score"] < after[second]["score"]
    stale = client.post("/api/reading/profile/undo-more", json=undo, headers=ORIGIN)
    assert stale.status_code == 409
    profile = client.put("/api/reading/profile", headers=ORIGIN, json={
        "version": restored.json()["version"], "interests": ["Gaza", "NOS"],
    }).json()
    assert profile["interests"] == ["Gaza"]
    profile = client.post(
        f"/api/reading/articles/{selected['id']}/less",
        json={"target": "topic", "topic": "Gaza"}, headers=ORIGIN,
    ).json()["profile"]
    assert {item["key"] for item in profile["learned"]} == {"topic:gaza", "less:topic:gaza"}
    cleared = client.post("/api/reading/profile/forget", headers=ORIGIN, json={
        "version": profile["version"], "topic": "Gaza",
    }).json()
    assert cleared["learned"] == [] and cleared["interests"] == []


def test_foryou_spreads_publishers_and_includes_sparse_subscriptions(client, login):
    login()
    with SessionLocal() as db:
        for key, name, count, age, title, subscribed in (
            ("nos", "NOS Nieuws", 60, 2, "Kabinet over energie", False),
            ("nos-binnenland", "NOS Binnenland", 30, 2, "Regering over woningbouw", False),
            ("nos-teletekst", "NOS Teletekst", 10, 2, "Conflict rond verkiezingen", False),
            ("ad", "AD", 60, 2, "Gemeenteraad bespreekt beleid", False),
            ("fd", FD, 20, 2, "Inflatie op de beurs", True),
            ("ft", "Financial Times", 15, 2, "Markets react to war in Ukraine", True),
            ("ftm", "Follow the Money", 2, 48, "Onderzoek naar onnodige subsidies", True),
        ):
            source_id = insert_source(db, name, catalog_key=key, subscribed=subscribed)
            for i in range(count):
                insert_story(
                    db, f"{key}-{i}", f"{title} {i}", sources=(name,), hours=age,
                    source_id=source_id, position=0,
                    section="Teletekst" if key == "nos-teletekst" else "",
                )
    items = list(foryou(client).values())
    names = [item["source_name"] for item in items]
    counts = Counter(names)
    assert len(items) == reading_router.FOR_YOU_LIMIT
    assert all(count / len(items) <= 0.25 for count in counts.values())
    assert counts == {FD: 10, "FT": 10, "Follow the Money": 1, "NOS": 10, "AD": 9}
    assert all(left != right for left, right in zip(names, names[1:], strict=False))
    assert any("Hard nieuws" in item["reasons"] for item in items if item["source_name"] == "FT")
    first_page = client.get("/api/reading/articles?view=foryou&limit=5").json()["items"]
    assert [item["id"] for item in first_page] == [item["id"] for item in items[:5]]


def test_nos_teletekst_and_news_share_one_publisher_and_one_card(client, login):
    login()
    nos = add(client, "nos")
    tt = add(client, "nos-teletekst")
    now = utcnow()
    with SessionLocal() as db:
        nos_source = db.get(ReadingSource, nos["id"])
        tt_source = db.get(ReadingSource, tt["id"])
        store_items(db, tt_source, [{
            "title": "Overstroming treft dorpen langs de Maas",
            "url": "https://nos.nl/teletekst#104", "key": "tt-voorbeeld",
            "published_at": now, "position": 0,
        }], now)
        store_items(db, nos_source, [{
            "title": "Overstroming treft meerdere dorpen aan de Maas",
            "url": "https://nos.nl/artikel/12345-voorbeeld",
            "published_at": now,
        }], now)
    items = list(foryou(client).values())
    assert len(items) == 1
    item = items[0]
    assert item["source_id"] == nos["id"] and item["source_name"] == "NOS"
    assert [source["name"] for source in item["sources"]] == ["NOS"]
    assert item["reasons"][0] == "Op NOS Teletekst"
    assert not any(reason.startswith(("Bij ", "Groot verhaal")) for reason in item["reasons"])
    per_paper = client.get(
        f"/api/reading/articles?view=sources&source_id={nos['id']}&source_id={tt['id']}"
    ).json()
    assert per_paper["total"] == 1 and len(per_paper["items"][0]["sources"]) == 1
    tt_item = client.get("/api/reading/articles?view=teletext").json()["items"][0]
    assert tt_item["source_name"] == "NOS" and tt_item["page_number"] == 102


@pytest.mark.parametrize(("metadata", "expected"), [
    ({"section": "Sport"}, True),
    ({"section": "Eredivisie"}, True),
    ({"labels": ["wielrennen"]}, True),
    ({"labels": ["Football"], "title": "Football final draws a record crowd"}, True),
    ({"labels": ["Formule 1"]}, True),
    ({"labels": ["F1"]}, True),
    ({"labels": ["schaatsen", "tennis"]}, True),
    ({"url": "https://voorbeeld.nl/nieuws/sports/voorbeeld"}, True),
    ({"url": "https://voorbeeld.nl/sport/uitslagen"}, True),
    ({"url": "https://voorbeeld.nl/nieuws/sportbeleid?url=/sport/"}, False),
    ({"section": "Politiek", "title": "Gemeente besluit over sportbeleid"}, False),
    ({"section": "Binnenland", "title": "Stadionramp tijdens voetbal",
      "topics": ["stadionramp", "voetbal"]}, False),
    ({"section": "Sport", "title": "Onderzoek naar gevolgen stadionramp"}, True),
])
def test_sport_uses_sections_paths_and_feed_labels(metadata, expected):
    assert text.is_sport(**metadata) is expected


def test_sport_view_excludes_sport_from_foryou_and_preserves_other_views(client, login):
    login()
    with SessionLocal() as db:
        source_id = insert_source(db, "Voorbeeldkrant")
        source = db.get(ReadingSource, source_id)
        now = utcnow()
        main = "Eredivisieclub wint het toernooi"
        tennis = "Tennisser wint finale van toernooi"
        stadium = "Gemeenteraad onderzoekt ramp in stadion"
        policy = "Wielrennen valt onder gemeentelijk sportbeleid"
        store_items(db, source, [
            {"title": main, "url": "https://voorbeeld.nl/sport/voetbal/1", "position": 0,
             "published_at": now - timedelta(hours=1)},
            {"title": stadium, "url": "https://voorbeeld.nl/nieuws/stadionramp", "position": 1,
             "published_at": now},
            {"title": tennis, "url": "https://voorbeeld.nl/nieuws/tennis", "position": 2,
             "categories": ["Nieuws", "Tennis"], "published_at": now - timedelta(hours=3)},
            {"title": policy, "url": "https://voorbeeld.nl/politiek/sportbeleid", "position": 3,
             "categories": ["Politiek"], "published_at": now},
        ], now)
        insert_story(db, "championship", main, sources=("Voorbeeldkrant",), source_id=source_id,
                     section="Sport", hours=2, story_key=db.scalar(
                         select(ReadingArticle.story_key).where(ReadingArticle.title == main)
                     ))
    sport = client.get("/api/reading/articles?view=sport").json()
    assert [item["title"] for item in sport["items"]] == [main, tennis]
    assert set(foryou(client)) == {stadium, policy}
    for path in ("view=latest", f"view=sources&source_id={source_id}"):
        items = client.get(f"/api/reading/articles?{path}").json()["items"]
        assert {item["title"] for item in items} == {main, tennis, stadium, policy}
    mark(client, sport["items"][0]["id"], "read")
    assert client.get("/api/reading/articles?view=sport").json()["total"] == 1
    assert client.get("/api/reading/articles?view=read").json()["items"][0]["title"] == main


def test_manual_sport_applies_to_the_story_and_restores_the_previous_value(client, login):
    login()
    with SessionLocal() as db:
        paper_id = insert_source(db, "Voorbeeldkrant")
        lead, other = insert_story(
            db, "finale", "Thuisploeg bereikt de finale", sources=("Voorbeeldkrant", "Dagblad B"),
            source_id=paper_id,
        )
        auto, = insert_story(db, "stadion", "Onderzoek naar het stadion", section="Sport")
        lead_id, other_id, auto_id = lead.id, other.id, auto.id

    def stories(view, **params):
        response = client.get("/api/reading/articles", params={"view": view, **params})
        assert response.status_code == 200
        return {item["story_key"]: item for item in response.json()["items"]}

    def classify(article_id, sport, **condition):
        return client.put(f"/api/reading/articles/{article_id}/sport", headers=ORIGIN,
                          json={"sport": sport, **condition})

    assert set(stories("foryou")) == {"finale"}
    assert set(stories("sport")) == {"stadion"}
    result = classify(other_id, True)
    assert result.status_code == 200 and result.json() == {"previous": None}
    assert not stories("foryou")
    assert len(stories("sport")["finale"]["sources"]) == 2
    with SessionLocal() as db:
        insert_story(db, "finale", "Thuisploeg bereikt de finale", sources=("Dagblad C",), hours=0)
        export = privacy_export(db, OWNER)
        assert export["reading_story_sport"] == [{"story_key": "finale", "sport": True}]
    assert len(stories("sport", q="finale")["finale"]["sources"]) == 3
    assert not stories("foryou", q="finale")
    assert set(stories("latest")) == {"finale", "stadion"}
    assert set(stories("sources", source_id=paper_id)) == {"finale"}

    assert classify(lead_id, False).json() == {"previous": True}
    assert set(stories("foryou")) == {"finale"}
    assert set(stories("sport")) == {"stadion"}
    assert classify(other_id, None, expected=True).status_code == 409
    assert classify(other_id, True, expected=False).json() == {"previous": False}
    assert set(stories("sport")) == {"finale", "stadion"}
    assert classify(lead_id, None, expected=True).json() == {"previous": True}
    assert set(stories("foryou")) == {"finale"}

    assert classify(auto_id, False).json() == {"previous": None}
    assert set(stories("foryou")) == {"finale", "stadion"}
    assert not stories("sport")
    assert classify(auto_id, None, expected=False).json() == {"previous": False}
    assert set(stories("sport")) == {"stadion"}
    with SessionLocal() as db:
        assert privacy_export(db, OWNER)["reading_story_sport"] == []


def test_manual_sport_requires_login_origin_and_ownership(client, login):
    with SessionLocal() as db:
        owner_article, = insert_story(db, "zelfde", "Finale in de buurt")
        owner_id = owner_article.id
        db.add(User(
            id="another-reader", email="andere-lezer@voorbeeld.nl", name="Voorbeeld",
            password_hash=hasher.hash("test-andere-lezer"),
        ))
        db.commit()
        other_article, = insert_story(
            db, "zelfde", "Finale in de buurt", user_id="another-reader",
        )
        other_id = other_article.id
    path = f"/api/reading/articles/{owner_id}/sport"
    assert client.put(path, headers=ORIGIN, json={"sport": True}).status_code == 401
    login()
    assert client.put(path, json={"sport": True}).status_code == 403
    assert client.put(path, headers=ORIGIN, json={}).status_code == 422
    assert client.put(path, headers=ORIGIN, json={"sport": "true"}).status_code == 422
    assert client.put(
        f"/api/reading/articles/{other_id}/sport", headers=ORIGIN, json={"sport": True}
    ).status_code == 404
    assert client.put(path, headers=ORIGIN, json={"sport": True}).status_code == 200
    client.cookies.clear()
    login(email="andere-lezer@voorbeeld.nl", password="test-andere-lezer")
    result = client.get("/api/reading/articles?view=foryou").json()
    assert [item["id"] for item in result["items"]] == [other_id]
    with SessionLocal() as db:
        assert privacy_export(db, "another-reader")["reading_story_sport"] == []


# ---------- Liveblogs ----------


@pytest.mark.parametrize(("metadata", "expected"), [
    ({"url": "https://nos.nl/liveblog/2500001-storm-trekt-over-het-land"}, True),
    ({"url": "https://www.nu.nl/buitenland/1234567/liveblog-voorbeeldland.html"}, True),
    ({"url": "https://www.ad.nl/buitenland/live-oorlog-in-voorbeeldland~a1b2c3/"}, True),
    ({"url": "https://www.volkskrant.nl/nieuws/verkiezingen-live-de-uitslag~b1/"}, True),
    ({"url": "https://www.voorbeeld.nl/live/2026/dec/06/verkiezingen"}, True),
    ({"url": "https://www.voorbeeld.nl/nieuws/live-updates-storm"}, True),
    ({"title": "LIVE | Storm trekt over het land"}, True),
    ({"title": "Live | Kabinet presenteert plannen"}, True),
    ({"title": "Live: debat in de Tweede Kamer"}, True),
    ({"title": "🔴 LIVE Verkiezingsavond"}, True),
    ({"title": "Liveblog: storm trekt over het land"}, True),
    ({"title": "Oorlog in Voorbeeldland | Liveblog"}, True),
    ({"section": "Liveblog"}, True),
    ({"labels": ["Live"]}, True),
    ({"url": "https://www.voorbeeld.nl/cultuur/live-muziek-keert-terug"}, False),
    ({"url": "https://www.voorbeeld.nl/cultuur/kijk-live-mee-met-het-concert"}, False),
    ({"url": "https://www.voorbeeld.nl/economie/delivery-bedrijf-groeit"}, False),
    ({"url": "https://www.voorbeeld.nl/sport/oliver-wint-de-finale"}, False),
    ({"title": "Live-muziek keert terug in de kroeg"}, False),
    ({"title": "Live Nation koopt een festival"}, False),
    ({"title": "Oliver wint de finale"}, False),
    ({"title": "Langer leven door meer te bewegen"}, False),
    ({"title": "Band speelt live in het stadion", "section": "Cultuur"}, False),
    ({"section": "Binnenland", "labels": ["leven", "olivier"]}, False),
])
def test_liveblog_recognised_by_address_title_and_label(metadata, expected):
    assert text.is_liveblog(**metadata) is expected


LIVE_NOS = "https://nos.nl/liveblog/2500001-storm-trekt-over-het-land"


def test_pick_lead_prefers_an_ordinary_article_over_a_liveblog():
    pick = reading_router.pick_lead
    live = link("s-nos", "NOS", LIVE_NOS, position=0, body_status=None,
                title="Liveblog: storm trekt over het land")
    nos = link("s-nos", "NOS-artikel", NOS, position=9, body_status=None)
    fd = link("s-fd", "FD", FD_URL, position=9, body_status=None)
    vk = link("s-vk", "de Volkskrant", VK, position=0, body_status=None)
    assert pick([live, nos], set()).id == "NOS-artikel"
    # A subscription does not outweigh the ordinary article of the same story.
    assert pick([live, fd], {"s-nos"}).id == "FD"
    # Readable in Lezen still goes first: a liveblog beats an article that opens in the app.
    assert pick([live, vk], {"s-vk"}).id == "NOS"
    # Only a liveblog: it stays the lead.
    assert pick([live], set()).id == "NOS"
    # Per krant: the chosen source wins, its ordinary article before its liveblog.
    assert pick([live, nos, fd], set(), source_ids=["s-nos"]).id == "NOS-artikel"
    assert pick([live, fd], set(), source_ids=["s-nos"]).id == "NOS"


def test_liveblog_flag_and_separate_source_in_the_article_list(client, login):
    login()
    with SessionLocal() as db:
        nos_source = insert_source(db, "NOS")
        # Het liveblog is ouder: Nieuwste toont het nieuwste artikel van een verhaal. Zonder
        # expliciete tijd waren beide tijden op Windows soms gelijk en besliste de id.
        insert_links(db, "storm", "Storm trekt over het land", [
            ("NOS", LIVE_NOS, {
                "source_id": nos_source, "published_at": utcnow() - timedelta(hours=1, minutes=5),
            }),
            ("NOS", NOS, {"source_id": nos_source}),
        ])
        insert_links(db, "alleen-live", "LIVE | Verkiezingsavond in het land", [
            ("NOS", "https://nos.nl/liveblog/2500002-verkiezingsavond", {"source_id": nos_source}),
        ], hours=2)
    items = {
        item["title"]: item
        for item in client.get("/api/reading/articles?view=latest").json()["items"]
    }
    storm = items["Storm trekt over het land"]
    assert storm["url"] == NOS and storm["liveblog"] is False
    # The liveblog stays reachable as a separate choice of the same publisher.
    assert [(s["name"], s["liveblog"]) for s in storm["sources"]] == [
        ("NOS", False), ("NOS", True),
    ]
    only = items["LIVE | Verkiezingsavond in het land"]
    assert only["liveblog"] is True and "/liveblog/" in only["url"]


def test_liveblog_detail_refreshes_stale_text_when_opened(client, login, monkeypatch):
    login()
    with SessionLocal() as db:
        nos_source = insert_source(db, "NOS")
        row = insert_links(db, "live", "Liveblog: storm trekt over het land", [
            ("NOS", LIVE_NOS, {"source_id": nos_source}),
        ])[0]
        row.body_status = "full"
        row.body_words = 40
        row.body_fetched_at = utcnow() - timedelta(minutes=30)
        row.body_ciphertext = seal(
            {"blocks": [
                {"type": "p", "text": "De storm trekt vandaag over het land."},
                {"type": "time", "text": "14:32"},
                {"type": "h", "text": "Bomen omgewaaid"},
                {"type": "p", "text": "In het oosten zijn bomen omgewaaid."},
                {"type": "time", "text": "", "at": "2026-12-06T13:05:00+00:00"},
                {"type": "p", "text": "Het KNMI geeft code oranje af."},
            ]},
            OWNER,
            body_context(row.id),
        )
        db.commit()
        article_id = row.id
    detail = client.get(f"/api/reading/articles/{article_id}").json()
    assert detail["liveblog"] is True
    assert detail["body"]["refresh"] is True and detail["body"]["can_fetch"] is False
    assert [b["type"] for b in detail["body"]["blocks"]].count("time") == 2

    calls = []
    monkeypatch.setattr(
        reading_router.fulltext, "fetch_now",
        lambda db, user_id, article_id, force=True: calls.append(force),
    )
    response = client.post(
        f"/api/reading/articles/{article_id}/fulltext", json={"force": False, "refresh": True},
        headers=ORIGIN,
    )
    assert response.status_code == 200, response.text
    assert calls == [True]
    # Recently fetched: no new fetch is forced.
    with SessionLocal() as db:
        db.execute(
            update(ReadingArticle).where(ReadingArticle.id == article_id)
            .values(body_fetched_at=utcnow())
        )
        db.commit()
    assert client.get(f"/api/reading/articles/{article_id}").json()["body"]["refresh"] is False
    client.post(
        f"/api/reading/articles/{article_id}/fulltext", json={"force": False, "refresh": True},
        headers=ORIGIN,
    )
    assert calls == [True, False]


def test_ordinary_article_never_asks_for_a_refresh(client, login):
    login()
    with SessionLocal() as db:
        row = insert_links(db, "gewoon", "Kabinet presenteert plannen", [("NOS", NOS, {})])[0]
        row.body_status = "full"
        row.body_fetched_at = utcnow() - timedelta(hours=3)
        row.body_ciphertext = seal(
            {"blocks": [{"type": "p", "text": "Het kabinet presenteert plannen."}]},
            OWNER, body_context(row.id),
        )
        db.commit()
        article_id = row.id
    detail = client.get(f"/api/reading/articles/{article_id}").json()
    assert detail["liveblog"] is False and detail["body"]["refresh"] is False


def test_new_article_in_a_read_story_stays_read():
    """A story you read does not come back in Voor jou when another newspaper brings it later."""
    now = utcnow()
    with SessionLocal() as db:
        nos = ReadingSource(
            user_id=OWNER, kind="feed", name="NOS Nieuws", feed_url="https://nos.example/rss",
            site_url="https://nos.example", identity_hash="state-nos", cursor={},
        )
        krant = ReadingSource(
            user_id=OWNER, kind="feed", name="Krant", feed_url="https://krant.example/rss",
            site_url="https://krant.example", identity_hash="state-krant", cursor={},
        )
        db.add_all([nos, krant])
        db.flush()
        title = "Kabinet presenteert plan voor goedkopere kinderopvang in 2027"
        store_items(db, nos, [{
            "url": "https://nos.example/artikel/1", "title": title,
            "published_at": now - timedelta(hours=2),
        }], now)
        db.flush()
        first = db.scalar(select(ReadingArticle).where(ReadingArticle.source_id == nos.id))
        read_at = now - timedelta(hours=1)
        first.read_at = read_at
        db.flush()
        store_items(db, krant, [
            {"url": "https://krant.example/a/2", "title": title, "published_at": now},
            {"url": "https://krant.example/a/3",
             "title": "Storm legt treinverkeer in het noorden stil", "published_at": now},
        ], now)
        db.flush()
        same = db.scalar(select(ReadingArticle).where(ReadingArticle.url.endswith("/a/2")))
        other = db.scalar(select(ReadingArticle).where(ReadingArticle.url.endswith("/a/3")))
        assert same.story_key == first.story_key
        assert aware(same.read_at) == aware(read_at)
        assert same.hidden_at is None
        assert other.read_at is None and other.hidden_at is None


def test_returning_original_article_inherits_story_state(client, login):
    login()
    original = add(client, "nos")
    remaining = add(client, "ad")
    now = utcnow()
    title = "Kabinet presenteert plan voor goedkopere kinderopvang"
    first = {"url": "https://nos.example/artikel/1", "title": title}
    second = {"url": "https://krant.example/artikel/2", "title": title}
    with SessionLocal() as db:
        store_items(db, db.get(ReadingSource, original["id"]), [first], now)
        store_items(db, db.get(ReadingSource, remaining["id"]), [second], now)
        other = db.scalar(select(ReadingArticle).where(ReadingArticle.url == second["url"]))
        other.read_at = other.hidden_at = now
        db.commit()
    assert client.delete(
        f"/api/reading/sources/{original['id']}",
        params={"version": original["version"]},
        headers=ORIGIN,
    ).status_code == 204
    original = add(client, "nos")
    with SessionLocal() as db:
        assert store_items(db, db.get(ReadingSource, original["id"]), [first], now) == 1
        returned = db.scalar(select(ReadingArticle).where(ReadingArticle.url == first["url"]))
        assert returned.story_key == returned.url_hash
        assert returned.read_at is not None and aware(returned.read_at) == now
        assert returned.hidden_at is not None and aware(returned.hidden_at) == now


def test_removing_a_source_keeps_articles_another_source_brought(client, login, monkeypatch):
    login()
    nos = add(client, "nos")
    binnenland = add(client, "nos-binnenland")
    shared = "https://nos.nl/artikel/999101-gedeeld"
    own = "https://nos.nl/artikel/999102-alleen-nos"
    pages = {
        catalog.BY_KEY["nos"]["feed_url"]: rss("NOS Nieuws", [
            {"title": "Gedeeld bericht over de nieuwe dijkversterking", "url": shared,
             "date": now_rfc(0.5)},
            {"title": "Alleen in het algemene nieuws van vandaag", "url": own, "date": now_rfc(1)},
        ]),
        catalog.BY_KEY["nos-binnenland"]["feed_url"]: rss("NOS Binnenland", [
            {"title": "Gedeeld bericht over de nieuwe dijkversterking", "url": shared,
             "date": now_rfc(0.5)},
        ]),
    }
    monkeypatch.setattr(
        net, "download",
        lambda url, **kwargs: net.Page(url, pages[url], "application/rss+xml", None, None),
    )
    assert client.post("/api/reading/refresh", headers=ORIGIN).status_code == 200
    with SessionLocal() as db:
        row = db.scalar(select(ReadingArticle).where(ReadingArticle.url == shared))
        main, second = (nos, binnenland) if row.source_id == nos["id"] else (binnenland, nos)
        assert row.also == [{"source_id": second["id"], "name": second["name"]}]
        row.read_at = utcnow()
        db.commit()
    removed = client.delete(
        f"/api/reading/sources/{main['id']}?version={main['version']}", headers=ORIGIN
    )
    assert removed.status_code == 204, removed.text
    with SessionLocal() as db:
        kept = db.scalar(select(ReadingArticle).where(ReadingArticle.url == shared))
        assert kept is not None and kept.read_at is not None
        assert kept.source_id == second["id"] and kept.source_name == second["name"]
        assert kept.also == []
        if main is nos:
            assert db.scalar(select(ReadingArticle).where(ReadingArticle.url == own)) is None
    # The remaining source no longer refers to the removed one, and the article stays listed.
    items = client.get(f"/api/reading/articles?view=read&source_id={second['id']}").json()["items"]
    assert [item["url"] for item in items] == [shared]


def test_newsletter_links_skip_click_tracking_on_the_newspaper_domain():
    """Click trackers on the newspaper's own (sub)domain never become articles (no click)."""
    html = """<html><body>
    <a href="https://email.krant.example.nl/c/eJyNkM1uwjAQhF8l8rkHzDZgPAVBQX">
      Gemeente kiest voor nieuwe brug over het IJ</a>
    <a href="https://links.krant.example.nl/ls/click?upn=abc">
      Huizenprijzen dalen in alle regio's</a>
    <a href="https://www.krant.example.nl/r/abcdef0123456789abcdef">
      Kabinet valt over het asielplan</a>
    <a href="http://[kapot-adres/">Een kapotte link die niets mag breken hier</a>
    <a href="https://www.krant.example.nl/nieuws/2026/12/23/storm-legt-treinverkeer-stil-a1">
      Storm legt treinverkeer in het noorden stil</a>
    <a href="https://tracker.example.com/x?u=https%253A%252F%252Fwww.krant.example.nl%252Feconomie%252Finflatie-daalt-voor-het-eerst-a2">
      Inflatie daalt voor het eerst in maanden</a>
    <a href="https://sport.krant.example.nl/voetbal/bondscoach-kiest-nieuwe-aanvoerder-a3">
      Bondscoach kiest nieuwe aanvoerder voor het elftal</a>
    <a href="https://email.krant.example.nl/voetbal/bondscoach-kiest-andere-aanvoerder-a4">
      Bondscoach kiest andere aanvoerder voor het elftal</a>
    </body></html>"""
    assert [item["url"] for item in newsletters.links(html, "example.nl")] == [
        "https://www.krant.example.nl/nieuws/2026/12/23/storm-legt-treinverkeer-stil-a1",
        "https://www.krant.example.nl/economie/inflatie-daalt-voor-het-eerst-a2",
        "https://sport.krant.example.nl/voetbal/bondscoach-kiest-nieuwe-aanvoerder-a3",
    ]
    assert not newsletters.on_domain("http://[kapot-adres/", "example.nl")


def test_state_change_through_another_source_makes_old_version_stale(client, login, fake_web):
    """R01: members are locked together; the version check runs on the freshly locked row."""
    login()
    for key in ("fd", "volkskrant", "ad"):
        add(client, key)
    client.post("/api/reading/refresh", headers=ORIGIN)
    items = client.get("/api/reading/articles?view=latest").json()["items"]
    jansen = next(i for i in items if "Jansen" in i["title"])
    other_id = next(s["article_id"] for s in jansen["sources"] if s["article_id"] != jansen["id"])
    with SessionLocal() as db:
        version = db.get(ReadingArticle, jansen["id"]).version

    # A second device saves the story through another newspaper's article.
    saved = client.post(
        f"/api/reading/articles/{other_id}/state", json={"action": "save"}, headers=ORIGIN
    )
    assert saved.status_code == 200, saved.text
    stale = client.post(
        f"/api/reading/articles/{jansen['id']}/state",
        json={"action": "unsave", "version": version},
        headers=ORIGIN,
    )
    assert stale.status_code == 409
    with SessionLocal() as db:
        members = db.scalars(
            select(ReadingArticle).where(ReadingArticle.story_key == jansen["story_key"])
        ).all()
        assert members and all(member.saved_at for member in members)


# ---------- Alles hierboven gelezen ----------


def bulk(client, action, ids, **extra):
    return client.post(
        "/api/reading/articles/bulk-state",
        json={"action": action, "ids": ids},
        headers=ORIGIN,
        **extra,
    )


def latest_titles(client):
    response = client.get("/api/reading/articles?view=latest")
    assert response.status_code == 200, response.text
    return {item["title"] for item in response.json()["items"]}


def test_bulk_read_marks_whole_stories_without_learning_and_undoes(client, login):
    assert bulk(client, "read", ["00000000-0000-4000-8000-000000000001"]).status_code == 401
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
        storm = insert_story(db, "storm", "Storm in het noorden", sources=("NOS Nieuws", "AD"))
        brug = insert_story(db, "brug", "Nieuwe brug later klaar", topics=["brug"])
        oud = insert_story(db, "oud", "Al gelezen nieuws", read_at=utcnow() - timedelta(hours=2))
        blijft = insert_story(db, "blijft", "Dit blijft ongelezen")
        vreemd = insert_story(db, "vreemd", "Nieuws van een ander", user_id="ander")
        ids = [storm[0].id, storm[1].id, brug[0].id, oud[0].id, vreemd[0].id]
        blijft_id, vreemd_id = blijft[0].id, vreemd[0].id
    assert latest_titles(client) == {
        "Storm in het noorden", "Nieuwe brug later klaar", "Dit blijft ongelezen",
    }

    # Zonder Origin of met een ongeldige actie of lijst: geweigerd.
    no_origin = client.post(
        "/api/reading/articles/bulk-state", json={"action": "read", "ids": ids[:1]}
    )
    assert no_origin.status_code == 403
    assert bulk(client, "hide", ids[:1]).status_code == 422
    assert bulk(client, "read", []).status_code == 422
    too_many = [f"00000000-0000-4000-8000-{n:012d}" for n in range(101)]
    assert bulk(client, "read", too_many).status_code == 422

    response = bulk(client, "read", ids)
    assert response.status_code == 200, response.text
    changed = response.json()["changed"]
    # Eén artikel per veranderd verhaal; al gelezen en andermans artikelen tellen niet.
    assert changed == [storm[0].id, brug[0].id]
    assert latest_titles(client) == {"Dit blijft ongelezen"}
    with SessionLocal() as db:
        rows = {row.id: row for row in db.scalars(select(ReadingArticle))}
        assert rows[storm[1].id].read_at is not None and rows[brug[0].id].read_at is not None
        assert rows[blijft_id].read_at is None and rows[vreemd_id].read_at is None
        # Leert niets: geen voorkeuren uit een hele lijst wegwerken.
        profile = db.scalar(select(ReadingProfile).where(ReadingProfile.user_id == OWNER))
        assert profile is None or not profile.weights
        logged = db.scalars(select(AuditLog).where(AuditLog.user_id == OWNER))
        actions = [row.action for row in logged]
        assert actions.count("reading.articles_read_all") == 1

    # Ongedaan maken zet precies die verhalen terug; het al gelezen verhaal blijft gelezen.
    undo = bulk(client, "unread", changed)
    assert undo.status_code == 200 and undo.json()["changed"] == changed
    assert latest_titles(client) == {
        "Storm in het noorden", "Nieuwe brug later klaar", "Dit blijft ongelezen",
    }
    with SessionLocal() as db:
        assert db.get(ReadingArticle, oud[0].id).read_at is not None
    # Nogmaals: niets meer te veranderen.
    assert bulk(client, "unread", changed).json()["changed"] == []


def test_cleanup_forgets_choices_of_stories_without_articles():
    from app.reading.models import ReadingStorySport

    old = utcnow() - timedelta(days=40)
    with SessionLocal() as db:
        for key, when in (("weg", old), ("blijft", utcnow())):
            db.add(ReadingArticle(
                user_id=OWNER, source_name="Voorbeeld", url=f"https://www.example.nl/{key}",
                url_hash=key, title=f"Verhaal {key}", story_key=key,
                published_at=when, fetched_at=when,
            ))
            db.add(ReadingStorySport(user_id=OWNER, story_key=key, sport=True))
        db.add(ReadingProfile(user_id=OWNER, interests=[], muted=[], version=3, weights={
            "less:story:weg": -1.5, "less:story:blijft": -1.5, "less:topic:storm": -1.5,
            "topic:klimaat": 0.4,
        }))
        db.commit()
        assert cleanup(db, utcnow()) == 1
        assert db.scalars(select(ReadingStorySport.story_key)).all() == ["blijft"]
        profile = db.scalar(select(ReadingProfile))
        assert profile.weights == {
            "less:story:blijft": -1.5, "less:topic:storm": -1.5, "topic:klimaat": 0.4,
        }
        assert profile.version == 4
        # Nothing left to forget: the profile version stays.
        assert cleanup(db, utcnow()) == 0
        assert db.scalar(select(ReadingProfile)).version == 4


def test_undo_takes_back_what_an_action_learned(client, login):
    """R02: read, undo and read again learns once; undoing a bulk read takes nothing back."""
    login()
    with SessionLocal() as db:
        rows = insert_links(db, "klimaat", "Klimaattop in Belem eindigt met akkoord over bossen", [
            ("NOS", "https://nos.nl/artikel/klimaattop", {}),
        ])
        for row in rows:
            row.topics = ["klimaattop", "belem", "bossen"]
        db.commit()
        article_id = rows[0].id

    def weights():
        with SessionLocal() as db:
            profile = db.scalar(select(ReadingProfile))
            return {k: v for k, v in (profile.weights if profile else {}).items()
                    if k.startswith("topic:")}

    def act(action):
        response = client.post(
            f"/api/reading/articles/{article_id}/state", json={"action": action}, headers=ORIGIN
        )
        assert response.status_code == 200, response.text

    act("read")
    once = weights()
    assert once and all(v == pytest.approx(0.2) for v in once.values())
    act("unread")
    assert weights() == {}
    act("read")
    assert weights() == pytest.approx(once)
    # Saving twice in a row learns once; unsave takes it back.
    act("save")
    act("save")
    assert weights() and all(v == pytest.approx(0.55) for v in weights().values())
    act("unsave")
    assert weights() == pytest.approx(once)
    # Undoing twice takes back only once.
    act("unread")
    act("unread")
    assert weights() == {}

    # A bulk read learns nothing, so undoing it with a single "unread" takes nothing back.
    act("read")
    before = weights()
    act("unread")
    bulk = client.post(
        "/api/reading/articles/bulk-state", json={"action": "read", "ids": [article_id]},
        headers=ORIGIN,
    )
    assert bulk.json()["changed"] == [article_id]
    act("unread")
    assert weights() == {}
    assert before


def test_reading_history_orders_by_reading_moment_one_article_per_story():
    """R10: an old piece read just now counts; a big cluster takes one place."""
    now = utcnow()
    with SessionLocal() as db:
        for n in range(70):
            db.add(ReadingArticle(
                user_id=OWNER, source_name="Krant", url=f"https://voorbeeld.nl/r{n}",
                url_hash=f"r{n}", title=f"Verhaal {n}", story_key=f"s{n}",
                published_at=now - timedelta(hours=1), fetched_at=now,
                read_at=now - timedelta(hours=2 + n),
            ))
        for n in range(10):
            db.add(ReadingArticle(
                user_id=OWNER, source_name=f"Krant {n}", url=f"https://voorbeeld.nl/groot{n}",
                url_hash=f"groot{n}", title="Groot verhaal", story_key="groot",
                published_at=now - timedelta(hours=1), fetched_at=now,
                opened_at=now - timedelta(minutes=30 + n),
            ))
        db.add(ReadingArticle(
            user_id=OWNER, source_name="Krant", url="https://voorbeeld.nl/oud",
            url_hash="oud", title="Oud stuk", story_key="oud",
            published_at=now - timedelta(days=25), fetched_at=now - timedelta(days=25),
            read_at=now - timedelta(minutes=1),
        ))
        db.commit()
        history = reading_router.recommendation_history(db, OWNER, now)
    keys = [row.story_key for row in history]
    assert keys[:2] == ["oud", "groot"]
    assert len(keys) == len(set(keys)) == score.HISTORY_LIMIT
    assert history[1].url_hash == "groot0"  # the most recently opened article of the cluster


def test_adding_a_source_at_the_same_moment_gives_409_not_500(client, login, monkeypatch):
    """B05: the duplicate check can be passed by two requests at once; the database then
    refuses the second, and that must be a clear 409 (and every path takes the owner lock)."""
    login()
    add(client, "fd")
    locks = []
    original = reading_router.lock_owner
    monkeypatch.setattr(
        reading_router, "lock_owner",
        lambda db, user_id: locks.append(user_id) or original(db, user_id),
    )
    monkeypatch.setattr(reading_router, "check_unique", lambda db, user_id, digest: None)
    response = client.post("/api/reading/sources", json={"catalog_key": "fd"}, headers=ORIGIN)
    assert response.status_code == 409 and "staat al" in response.json()["detail"]
    assert locks == [OWNER]
    assert len(client.get("/api/reading/sources").json()["sources"]) == 1


def test_privacy_export_never_loads_the_sealed_article_text():
    """A08: an archive with long texts: the export reads only the exported columns."""
    import tracemalloc

    now = utcnow()
    with SessionLocal() as db:
        for n in range(150):
            db.add(ReadingArticle(
                user_id=OWNER, source_name="Krant", url=f"https://voorbeeld.nl/lang{n}",
                url_hash=f"lang{n}", title=f"Lang stuk {n}", story_key=f"lang{n}",
                published_at=now, fetched_at=now, body_status="full",
                body_ciphertext="x" * 200_000,
            ))
        db.commit()
    with SessionLocal() as db:
        tracemalloc.start()
        export = privacy_export(db, OWNER)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    assert len(export["reading_articles"]) == 150
    assert "body_ciphertext" not in export["reading_articles"][0]
    assert export["reading_articles"][0]["body_status"] == "full"
    assert peak < 10_000_000  # the texts alone would be 30 MB


def test_words_of_a_custom_source_name_stay_possible_subjects(client, login):
    """R04: 'Dossier Waterstof' blocks only its own full name, not the subject 'waterstof';
    a word in two own source names, and catalog publishers, stay blocked."""
    names = {"Dossier Waterstof", "Tweakers Nieuws", "Tweakers Reviews"}
    blocked = text.source_topic_names(names)
    assert "dossier waterstof" in blocked and "waterstof" not in blocked
    assert "tweakers" in blocked and "reviews" not in blocked
    assert "volkskrant" in blocked
    login()
    with SessionLocal() as db:
        insert_source(db, "Dossier Waterstof")
    saved = client.put(
        "/api/reading/profile",
        json={"version": None, "interests": ["waterstof"], "muted": ["Dossier Waterstof"]},
        headers=ORIGIN,
    ).json()
    assert saved["interests"] == ["waterstof"] and saved["muted"] == []


def test_corrected_title_derives_subjects_again_and_position_is_current():
    """B10: a feed correction with a sport label is recognised; the position follows the feed."""
    now = utcnow()
    with SessionLocal() as db:
        source = db.get(ReadingSource, insert_source(db, "Regio Correctie"))
        item = {"url": "https://regio.example/c1", "title": "Wedstrijd in het stadion",
                "published_at": now, "position": 0}
        store_items(db, source, [item], now)
        db.commit()
        row = db.scalar(select(ReadingArticle))
        assert row.position == 0 and "eredivisie" not in (row.topics or [])
        store_items(db, source, [{
            **item, "title": "Ajax wint ruim in het stadion", "categories": ["Eredivisie"],
            "position": 7,
        }], now)
        db.commit()
        row = db.scalar(select(ReadingArticle))
        assert row.title == "Ajax wint ruim in het stadion"
        assert row.section == "Eredivisie" and "eredivisie" in row.topics
        assert text.is_sport(section=row.section, url=row.url, topics=row.topics, title=row.title)
        assert row.position == 7


@pytest.mark.parametrize("subscribed_first", [True, False])
def test_subscription_counts_whichever_feed_arrived_first(subscribed_first):
    """R07: the same address in two feeds; the subscribed one first or only in 'also'."""
    now = utcnow()
    with SessionLocal() as db:
        plain = db.get(ReadingSource, insert_source(db, "Krant Algemeen"))
        paid = db.get(ReadingSource, insert_source(db, "Krant Abonnement", subscribed=True))
        order = [paid, plain] if subscribed_first else [plain, paid]
        for source in order:
            store_items(db, source, [{
                "url": "https://krant.example.nl/artikel/gedeeld", "title": "Gedeeld artikel",
                "published_at": now, "position": 5,
            }], now)
        db.commit()
        row = db.scalar(select(ReadingArticle))
        assert score.article_sources(row) == {plain.id, paid.id}
        ranking = score.score_story([row], None, {paid.id}, now)
    assert ranking["score"] == pytest.approx(
        score.score_story([row], None, set(), now)["score"] + score.SUBSCRIPTION_BONUS
    )
