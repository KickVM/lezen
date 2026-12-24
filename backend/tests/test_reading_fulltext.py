"""Lezen, full text: extraction and sanitising, publisher adapters, sealed logins, re-login
on an expired session, the pace per site, scoping, privacy and cleanup.

Every page, login and address here is made up. No real newspaper is contacted: the network
is an httpx.MockTransport that plays a fictional version of each publisher's site.
"""

import base64
import json
import logging
from datetime import timedelta
from io import BytesIO
from urllib.parse import parse_qs

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import select, text, update

from app.auth.security import hasher
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.reading import extract, fulltext, net, publishers
from app.reading.models import ReadingArticle, ReadingLogin, ReadingSource
from app.reading.store import cleanup
from app.users.models import User, utcnow
from app.users.privacy import privacy_export

ORIGIN = {"Origin": "http://localhost:3000"}
OWNER = "test-owner"
SECRET = "geheim-wachtwoord-123"
EMAIL = "lezer@voorbeeld.nl"
KEY = base64.urlsafe_b64encode(b"k" * 32).decode()


def words(count, start="Dit"):
    return " ".join([start] + ["woord, en nog een zin met inhoud"] * (count // 7))


def paragraphs(count=6, size=60):
    return "".join(f"<p>{words(size, f'Alinea{i}')}.</p>" for i in range(count))


@pytest.fixture
def sealed(monkeypatch):
    monkeypatch.setattr(get_settings(), "reading_encryption_key", SecretStr(KEY))


@pytest.fixture
def web(monkeypatch):
    """A fictional internet: register handlers per host and path; requests are recorded."""
    routes, calls = {}, []

    def handler(request):
        calls.append(request)
        key = (request.method, request.url.host, request.url.path)
        route = routes.get(key) or routes.get((request.method, request.url.host, "*"))
        if route is None:
            return httpx.Response(404, text="<html><body>Niet gevonden</body></html>")
        return route(request) if callable(route) else route

    monkeypatch.setattr(net, "resolve", lambda host, port: {"93.184.215.14"})
    monkeypatch.setattr(net.Session, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(net, "PACER", net.Pacer(interval=0))
    return routes, calls


def html(body, *, html_class="", body_class="", head=""):
    return (
        f'<!doctype html><html class="{html_class}"><head>{head}</head>'
        f'<body class="{body_class}">{body}</body></html>'
    )


def ld(data):
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def add_article(db, url, *, source_name="Krant", saved=False, user_id=OWNER, kind="feed"):
    source = ReadingSource(
        user_id=user_id,
        kind=kind,
        name=source_name,
        feed_url=f"https://feeds.example.nl/{source_name}",
        site_url=url,
        identity_hash=f"{user_id}-{source_name}-{url}",
        cursor={},
        last_count=0,
        version=1,
    )
    db.add(source)
    db.flush()
    article = ReadingArticle(
        user_id=user_id,
        source_id=source.id,
        source_name=source_name,
        url=url,
        url_hash=url,
        title="Een fictief artikel",
        summary="De intro uit de feed.",
        story_key=url,
        published_at=utcnow() - timedelta(hours=1),
        saved_at=utcnow() if saved else None,
        topics=[],
        also=[],
        version=1,
    )
    db.add(article)
    db.commit()
    return article.id, source.id


# ---------- Extraction and sanitising ----------


def test_extract_keeps_text_and_safe_images_only():
    page = html(
        """
        <header><nav>Menu Home Nieuws</nav></header>
        <article class="article-body">
          <h1>Titel komt uit de feed</h1>
          <p onclick="steal()">Eerste alinea met <b>vet</b> en een
             <a href="javascript:x()">link</a>,
             lang genoeg om als echte tekst te tellen in dit verhaal.</p>
          <script>alert('weg')</script><style>p{color:red}</style>
          <iframe src="https://tracker.example.com/pixel"></iframe>
          <img src="https://tracker.example.com/p.gif" width="1" height="1">
          <figure><img src="//img.example.nl/foto.jpg" alt="alt"><figcaption>Een bijschrift
            </figcaption></figure>
          <img src="javascript:alert(1)"><img src="data:image/png;base64,AAAA">
          <img src="http://img.example.nl/onveilig.jpg">
          <h2>Tussenkop</h2>
          <blockquote><p>"Een citaat van iemand", zegt de bron.</p></blockquote>
          <ol><li>Eerste punt van de lijst</li><li>Tweede punt</li></ol>
          <div class="share-buttons"><p>Deel dit artikel op sociale media, nu meteen.</p></div>
          <p>Tweede alinea, ook met genoeg woorden om mee te tellen, zoals het hoort.</p>
          <h2>Lees ook</h2>
          <p>Een heel ander artikel dat niet bij dit verhaal hoort maar wel lang is.</p>
        </article>
        <footer><p>Copyright en een lange voettekst die niet meetelt.</p></footer>
        """
    )
    found = extract.extract(page, "https://www.example.nl/artikel")
    kinds = [b["type"] for b in found.blocks]
    assert kinds == ["p", "img", "h", "quote", "list", "p"]
    first = found.blocks[0]["text"]
    assert first.startswith("Eerste alinea met vet en een link,")
    assert found.blocks[1] == {
        "type": "img",
        "src": "https://img.example.nl/foto.jpg",
        "caption": "Een bijschrift",
    }
    assert found.blocks[4] == {
        "type": "list",
        "ordered": True,
        "items": ["Eerste punt van de lijst", "Tweede punt"],
    }
    dump = json.dumps(found.blocks)
    for bad in ("<", "script", "steal", "alert", "javascript", "data:", "tracker", "http://"):
        assert bad not in dump
    assert "Lees ook" not in dump and "ander artikel" not in dump and "Deel dit" not in dump
    assert found.words > 30 and extract.minutes(found.words) == 1


def test_extract_uses_structured_body_when_the_page_has_less():
    body = "Eerste alinea van het stuk.\n\nTweede alinea &amp; meer.\n" + words(120)
    page = html(
        "<main><p>Korte teaser.</p></main>",
        head=ld(
            {
                "@context": "https://schema.org",
                "@graph": [
                    {
                        "@type": "NewsArticle",
                        "articleBody": body,
                        "isAccessibleForFree": "False",
                        "hasPart": {
                            "@type": "WebPageElement",
                            "isAccessibleForFree": False,
                            "cssSelector": ".paywall",
                        },
                        "author": [{"@type": "Person", "name": "Anna Voorbeeld"}],
                        "image": {"url": "https://img.example.nl/groot.jpg"},
                    }
                ],
            }
        ),
    )
    found = extract.extract(page, "https://www.example.nl/a")
    assert [b["text"] for b in found.blocks[:2]] == [
        "Eerste alinea van het stuk.",
        "Tweede alinea & meer.",
    ]
    assert found.free is False and found.paywall_selectors == [".paywall"]
    assert found.authors == ["Anna Voorbeeld"] and found.image == "https://img.example.nl/groot.jpg"


def test_extract_keeps_picture_sources_captionless_photos_cdn_urls_and_og_image():
    srcset = (
        "https://images0.persgroep.net/rcs/abc?w=400&amp;fm=webp 400w, "
        "https://images0.persgroep.net/rcs/abc?w=1200&amp;fm=webp&amp;utm_source=rss 1200w"
    )
    page = html(
        f"""
        <article class="article-body">
          <p>Eerste alinea met voldoende tekst om het artikel duidelijk te herkennen.</p>
          <figure>
            <picture>
              <source type="image/webp" srcset="{srcset}">
              <img src="https://images0.persgroep.net/rcs/fallback.jpg">
            </picture>
          </figure>
          <p>Tweede alinea met nog meer inhoudelijke tekst over het onderwerp van dit stuk.</p>
          <img class="avatar" src="https://cdn.example.nl/auteur.jpg">
          <img src="https://media.beehiiv.com/cdn-cgi/image/width=1024/inline-photo">
          <img src="https://doubleclick.net/ad.png">
        </article>
        """,
        head='<meta property="og:image" content="https://cdn.example.nl/cover?w=1600&amp;tracker=9">',
    )
    found = extract.extract(page, "https://www.volkskrant.nl/nieuws/artikel~b1/")
    imgs = [b for b in found.blocks if b["type"] == "img"]
    assert imgs == [
        {
            "type": "img",
            "src": "https://images0.persgroep.net/rcs/abc?w=1200&fm=webp",
            "caption": "",
        },
        {
            "type": "img",
            "src": "https://media.beehiiv.com/cdn-cgi/image/width=1024/inline-photo",
            "caption": "",
        },
    ]
    assert found.image == "https://cdn.example.nl/cover?w=1600"


def test_srcset_preserves_commas_inside_cloudflare_image_url():
    from bs4 import BeautifulSoup

    url = "https://media.beehiiv.com/cdn-cgi/image/fit=scale-down,onerror=redirect/photo.jpg"
    assert extract._srcset_candidates(f"{url} 800w") == [(800, url)]
    img = BeautifulSoup(f'<img srcset="{url} 800w">', "html.parser").img
    assert extract.best_src(img, "https://ai-report.beehiiv.com/p/test") == url


@pytest.mark.parametrize(
    ("small", "large"),
    [
        ("https://cdn.example.nl/foto?id=1&w=320&fm=webp",
         "https://cdn.example.nl/w/1200/h/800/foto?format=jpeg&id=1"),
        ("https://image.volkskrant.nl/101/feature-crop/320/320/voorbeeld",
         "https://image.volkskrant.nl/101/width/1280/voorbeeld"),
        ("https://images.cdn.nos.nl/A/b/voorbeeld/0x10x800x600-320x240.webp",
         "https://images.cdn.nos.nl/A/b/voorbeeld/0x0x1200x900-1200x900.jpg"),
        ("https://images.nu.nl/m/voorbeeld_sqr256/0/0/200/200/oud.jpg",
         "https://images.nu.nl/m/voorbeeld_wd1280/0/0/1280/720/nieuw.jpg"),
    ],
)
def test_extract_merges_adjacent_image_variants(small, large):
    found = extract.extract(html(
        f'<article><img src="{small}"><figure><img src="{large}">'
        f"<figcaption>Bijschrift</figcaption></figure>{paragraphs(4)}</article>"
    ))
    assert found.blocks[0] == {"type": "img", "src": large, "caption": "Bijschrift"}
    assert found.blocks[1]["type"] == "p"


def test_image_identity_keeps_query_parameters_that_select_the_asset():
    first = {"src": "https://cdn.example.nl/foto?id=1&w=320"}
    second = {"src": "https://cdn.example.nl/foto?id=2&w=1280"}
    assert extract.merge_image_variants(first, second) is None


@pytest.mark.parametrize(("cached", "cover_width"), [(False, 400), (True, 400), (True, 1600)])
def test_ad_opening_image_keeps_best_url_and_caption(
    client, login, web, monkeypatch, cached, cover_width
):
    def ad_image(path):
        token = base64.urlsafe_b64encode(path.encode()).decode().rstrip("=")
        return f"https://images.ad.nl/{token}/voorbeeld"

    cover = ad_image(f"abcdef012345/dio/1001/fit-width/{cover_width}")
    small = ad_image("dio/1001/focus-and-fill/0.5/0.5/676/400")
    large = ad_image("dio/1001/fit-width/1352")
    other = ad_image("dio/1002/fit-width/1352")
    article_url = "https://www.ad.nl/nieuws/voorbeeld~a1234/"
    routes, _ = web
    routes[("GET", "www.ad.nl", "/nieuws/voorbeeld~a1234/")] = httpx.Response(
        200, text=html(
            '<article id="article-content">'
            f'<img src="{small}" alt="Voorbeeld"><figure><img src="{large}">'
            f"<figcaption>Bijschrift</figcaption></figure>{paragraphs(4)}"
            f'<img src="{other}"></article>',
            head=ld({"@type": "NewsArticle", "isAccessibleForFree": True}),
        ),
    )
    login()
    with SessionLocal() as db:
        article_id, _ = add_article(db, article_url, source_name="AD")
        row = db.get(ReadingArticle, article_id)
        row.image_url = cover
        if cached:
            row.body_status = "full"
            row.body_words = 300
            row.body_ciphertext = fulltext.seal(
                {"v": 1, "blocks": [
                    {"type": "p", "text": "Een verzonnen intro."},
                    {"type": "p", "text": "Een tweede inleidende alinea."},
                    {"type": "img", "src": small, "caption": ""},
                    {"type": "img", "src": large, "caption": "Bijschrift"},
                    {"type": "p", "text": "Een verzonnen alinea."},
                    {"type": "img", "src": other, "caption": ""},
                ]},
                OWNER, fulltext.body_context(article_id),
            )
        db.commit()
    path = f"/api/reading/articles/{article_id}"
    response = client.get(path) if cached else client.post(
        f"{path}/fulltext", json={"force": True}, headers=ORIGIN
    )
    assert response.status_code == 200
    detail = response.json()
    assert detail["image_url"] is None
    assert detail["body"]["status"] == "full"
    first, second = [b for b in detail["body"]["blocks"] if b["type"] == "img"]
    first_slot = "cover" if cover_width > 1352 else (3 if cached else 0)
    assert first["src"].split("?v=")[0] == f"{path}/images/{first_slot}"
    assert first["caption"] == "Bijschrift" and len(first["src"].split("?v=")[1]) == 10
    if cached:
        assert second["src"].split("?v=")[0] == f"{path}/images/5"

    requested = []

    def fake_download(url, **options):
        requested.append(url)
        buf = BytesIO()
        Image.new("RGB", (200, 120)).save(buf, format="PNG")
        return net.Page(url, buf.getvalue(), "image/png", None, None)

    monkeypatch.setattr(net, "download", fake_download)
    assert client.get(first["src"]).status_code == 200
    assert client.get(second["src"]).status_code == 200
    assert requested == [cover if cover_width > 1352 else large, other]


def test_opening_article_proxies_cover_and_inline_cdn_images(
    client, login, sealed, web, monkeypatch
):
    routes, _ = web
    inline_srcset = "https://cdn.example.nl/foto?w=1200&amp;utm_medium=rss 1200w"
    routes[("GET", "nos.nl", "/artikel/met-fotos")] = httpx.Response(
        200,
        text=html(
            f"<main>{paragraphs(4)}"
            "<figure><picture>"
            f'<source type="image/webp" srcset="{inline_srcset}">'
            '<img src="https://cdn.example.nl/klein.jpg"></picture>'
            "<figcaption>Foto bij het artikel</figcaption></figure></main>",
            head='<meta property="og:image" content="https://cdn.example.nl/hoofdfoto?w=1600">',
        ),
    )
    login()
    with SessionLocal() as db:
        article_id, _ = add_article(db, "https://nos.nl/artikel/met-fotos", source_name="NOS")
    detail = client.post(
        f"/api/reading/articles/{article_id}/fulltext", json={"force": True}, headers=ORIGIN
    ).json()
    assert detail["image_url"].startswith(f"/api/reading/articles/{article_id}/images/cover?v=")
    imgs = [b for b in detail["body"]["blocks"] if b["type"] == "img"]
    assert len(imgs) == 1 and imgs[0]["caption"] == "Foto bij het artikel"

    requested = []

    def fake_download(url, **options):
        requested.append(url)
        buf = BytesIO()
        Image.new("RGB", (200, 120)).save(buf, format="PNG")
        return net.Page(url, buf.getvalue(), "image/png", None, None)

    monkeypatch.setattr(net, "download", fake_download)
    assert client.get(detail["image_url"]).status_code == 200
    assert client.get(imgs[0]["src"]).status_code == 200
    assert requested == [
        "https://cdn.example.nl/hoofdfoto?w=1600",
        "https://cdn.example.nl/foto?w=1200",
    ]


# ---------- Publisher adapters: teaser or full ----------


def page(url, text, status=200):
    return net.Response(url, status, text, {}, [])


def judge(url, text, status=200):
    adapter = publishers.for_url(url)
    response = page(url, text, status)
    return adapter.key, adapter.judge(response, adapter.read(response))


def test_adapters_tell_teaser_from_full_text():
    full = f'<div class="article-content">{paragraphs(8)}</div>'
    assert judge("https://fd.nl/x/1", html(full, html_class="article no-access upsell-login")) == (
        "fd",
        "login",
    )
    assert judge("https://fd.nl/x/1", html(full, html_class="article no-access")) == (
        "fd",
        "teaser",
    )
    assert judge("https://fd.nl/x/1", html(full, html_class="article has-access")) == (
        "fd",
        "full",
    )
    # Follow the Money sends the text along to visitors; without a member session Lezen
    # does not take it.
    ftm = f'<article class="article"><div class="body">{paragraphs(10)}</div></article>'
    assert judge(
        "https://www.ftm.nl/artikelen/x", html(ftm, body_class="secondary logged_out not_member")
    ) == ("ftm", "login")
    assert judge(
        "https://www.ftm.nl/artikelen/x", html(ftm, body_class="secondary logged_in member")
    ) == ("ftm", "full")
    # DPG: a free article is full without login, a paid one needs the login.
    dpg = f'<article id="article-content">{paragraphs(6)}</article>'
    assert judge(
        "https://www.volkskrant.nl/a~b1/",
        html(dpg, head=ld({"@type": "NewsArticle", "isAccessibleForFree": True})),
    ) == ("dpg", "full")
    assert judge(
        "https://www.ad.nl/a~b2/",
        html(
            dpg + '<button data-button-state="not-logged-in">Bewaar</button>',
            head=ld({"@type": "NewsArticle", "isAccessibleForFree": False}),
        ),
    ) == ("dpg", "login")
    # Bot checks are reported, never worked around.
    assert judge(
        "https://www.ft.com/content/1", "<title>Security Verification</title>", status=403
    ) == ("ft", "blocked")
    assert judge("https://nos.nl/artikel/1", html(f"<main>{paragraphs(3)}</main>")) == (
        "nos",
        "full",
    )
    assert publishers.for_url("https://blog.example.org/x").key == "generic"


def test_ai_report_public_text_and_real_pro_teaser():
    assert publishers.for_url("https://ai-report.beehiiv.com/p/public").key == "aireport"
    assert publishers.for_url("https://andere.beehiiv.com/p/post").key == "generic"
    adapter = publishers.PUBLISHERS["aireport"]
    public = html(
        f'<div id="content-blocks">{paragraphs(8, 240)}'
        '<p>Al geabonneerd? Inloggen</p><p>Dit zit achter de betaalmuur: Pro analyse</p></div>',
        head=ld({"@type": "NewsArticle", "isAccessibleForFree": False}),
    )
    response = page("https://ai-report.beehiiv.com/p/public", public)
    found = adapter.read(response)
    assert found.words >= 200
    assert adapter.judge(response, found) == "full"
    assert not any(
        "geabonneerd" in b.get("text", "") or "betaalmuur" in b.get("text", "")
        for b in found.blocks
    )
    # T12: the public part ends with a marker, so the reader says so and does not auto-read.
    assert found.blocks[-1] == {"type": "paywall", "text": ""}
    whole = html(f'<div id="content-blocks">{paragraphs(8, 240)}</div>')
    found = adapter.read(page("https://ai-report.beehiiv.com/p/heel", whole))
    assert not any(b.get("type") == "paywall" for b in found.blocks)

    pro = html('<div class="paywalled-content">Al geabonneerd? Inloggen</div>',
               head=ld({"@type": "NewsArticle", "isAccessibleForFree": False}))
    response = page("https://ai-report.beehiiv.com/p/pro", pro)
    found = adapter.read(response)
    assert found.words < 200 and adapter.judge(response, found) == "teaser"


def test_dpg_privacy_page_is_passed_like_the_page_itself_does(web):
    routes, calls = web
    gate = (
        "https://myprivacy.dpgmedia.nl/consent?siteKey=x&callbackUrl="
        "https%3A%2F%2Fwww.nu.nl%2Fprivacy-gate%2Faccept%3FredirectUri%3D%252Fa%252F1"
    )
    routes[("GET", "www.nu.nl", "/a/1")] = lambda r: (
        httpx.Response(200, text=html(f"<main>{paragraphs(4)}</main>"))
        if "authId" in r.headers.get("cookie", "")
        else httpx.Response(302, headers={"Location": gate})
    )
    callback = (
        "https%3A%2F%2Fwww.nu.nl%2Fprivacy-gate%2Faccept%3FredirectUri%3D%252Fa%252F1"
        "%26authId%3Dabc"
    )
    routes[("GET", "myprivacy.dpgmedia.nl", "/consent")] = httpx.Response(
        200, text=f"<script>const u = new URL(decodeURIComponent('{callback}'))</script>"
    )
    routes[("GET", "www.nu.nl", "/privacy-gate/accept")] = httpx.Response(
        302, headers={"Location": "/a/1", "Set-Cookie": "authId=abc; Path=/; Domain=nu.nl"}
    )
    adapter = publishers.for_url("https://www.nu.nl/a/1")
    with net.Session() as session:
        response = adapter.open(session, "https://www.nu.nl/a/1")
    assert response.status == 200 and adapter.judge(response, adapter.read(response)) == "full"
    # A forward to another site is refused.
    routes[("GET", "myprivacy.dpgmedia.nl", "/consent")] = httpx.Response(
        200, text="<script>decodeURIComponent('https%3A%2F%2Fevil.example.com%2Fsteal')</script>"
    )
    routes[("GET", "www.nu.nl", "/b/2")] = httpx.Response(302, headers={"Location": gate})
    with net.Session() as session, pytest.raises(net.FetchError):
        adapter.open(session, "https://www.nu.nl/b/2")
    assert not any(c.url.host == "evil.example.com" for c in calls)


# ---------- Logging in ----------


def ftm_site(routes, *, password=SECRET, logins=None):
    form = """<form action="/inloggen" method="post" id="login-form">
      <input id="username" type="text" inputmode="email" name="_username" value="">
      <input id="password" type="password" name="_password" value="">
      <input type="checkbox" name="_remember_me" value="on" checked>
      <button type="submit">Inloggen</button></form>"""
    routes[("GET", "www.ftm.nl", "/inloggen")] = httpx.Response(
        200, text=html(form, body_class="logged_out not_member")
    )

    def post(request):
        data = parse_qs(request.content.decode())
        if logins is not None:
            logins.append(data.get("_username", [""])[0])
        if data.get("_password") == [password] and data.get("_remember_me") == ["on"]:
            return httpx.Response(
                302, headers={"Location": "/", "Set-Cookie": "ftm_session=lid-123; Path=/"}
            )
        return httpx.Response(
            200,
            text=html(
                '<div class="error-message">Onjuiste inloggegevens</div>' + form,
                body_class="logged_out not_member",
            ),
        )

    routes[("POST", "www.ftm.nl", "/inloggen")] = post

    def member(request):
        cookie = request.headers.get("cookie", "")
        state = "logged_in member" if "ftm_session=lid-123" in cookie else "logged_out not_member"
        return state

    routes[("GET", "www.ftm.nl", "/")] = lambda r: httpx.Response(
        200, text=html("<p>Home</p>", body_class=member(r))
    )
    routes[("GET", "www.ftm.nl", "/artikelen/onderzoek")] = lambda r: httpx.Response(
        200,
        text=html(
            f'<article class="article"><div class="body">{paragraphs(8)}</div></article>',
            body_class=member(r),
        ),
    )


def test_ftm_form_login_and_wrong_password(web):
    routes, _ = web
    ftm_site(routes)
    adapter = publishers.PUBLISHERS["ftm"]
    with net.Session() as session:
        adapter.login(session, EMAIL, SECRET)
        cookies = session.cookies()
    assert any(c["name"] == "ftm_session" for c in cookies)
    with net.Session() as session, pytest.raises(publishers.LoginError) as error:
        adapter.login(session, EMAIL, "fout")
    assert error.value.code == "credentials"


def test_ftm_alert_danger_wrong_credentials_is_not_changed(web):
    routes, _ = web
    ftm_site(routes)
    routes[("POST", "www.ftm.nl", "/inloggen")] = httpx.Response(
        302, headers={"Location": "/inloggen"}
    )
    routes[("GET", "www.ftm.nl", "/inloggen")] = httpx.Response(
        200,
        text=html(
            '<div class="alert alert-danger">Verkeerd wachtwoord of e-mailadres.</div>'
            '<form action="/inloggen" method="post"><input type="email" name="_username">'
            '<input type="password" name="_password"></form>'
        ),
    )
    with net.Session() as session, pytest.raises(publishers.LoginError) as error:
        publishers.PUBLISHERS["ftm"].login(session, EMAIL, "fout")
    assert error.value.code == "credentials"


@pytest.mark.parametrize(
    ("user", "classes", "logged", "access"),
    [
        ({"loggedIn": True, "isMember": True}, "", True, True),
        ({"loggedIn": True, "isMember": False}, "", True, False),
        ({"loggedIn": False, "isMember": False}, "", False, False),
        (None, "logged_in member", True, True),
        (None, "logged_out not_member", False, False),
        (None, "logged_in no-member", True, False),
        # T11: the membership marker on its own element, without user JSON.
        (None, "logged_in|not_member", True, False),
        (None, "logged_in|no-member", True, False),
    ],
)
def test_ftm_user_state_and_css_fallback(user, classes, logged, access):
    script = f'<script>window.FTM.user = {json.dumps(user)};</script>' if user else ""
    body_class, _, element_class = classes.partition("|")
    if element_class:
        script += f'<div class="banner {element_class}">Word lid</div>'
    response = page("https://www.ftm.nl/artikelen/x", html(script, body_class=body_class))
    adapter = publishers.PUBLISHERS["ftm"]
    assert adapter.logged_in(response) is logged
    assert adapter.has_access(response) is access


def test_dpg_406_bot_manager_is_blocked():
    response = page(
        "https://login2.volkskrant.nl/authorize",
        '<title>Inlogpoging geblokkeerd</title><h1 id="error-page_title" '
        'class="bot-manager_title">Inlogpoging geblokkeerd</h1>',
        406,
    )
    assert publishers.walled(response)
    adapter = publishers.PUBLISHERS["dpg"]
    assert adapter.judge(response, adapter.read(response)) == "blocked"


def test_dpg_reuses_the_shared_login_on_both_newspapers(web):
    routes, calls = web
    form = (
        '<form action="/session" method="post"><input name="email" type="email">'
        '<input name="password" type="password"></form>'
    )
    marker = '<button data-button-state="logged-in">Bewaren</button>'
    routes[("GET", "www.volkskrant.nl", "/login")] = httpx.Response(
        302, headers={"Location": "https://login.dpgmedia.nl/signin"}
    )
    routes[("GET", "login.dpgmedia.nl", "/signin")] = httpx.Response(200, text=html(form))
    routes[("POST", "login.dpgmedia.nl", "/session")] = httpx.Response(
        302,
        headers={
            "Location": "https://www.volkskrant.nl/",
            "Set-Cookie": "dpg=test-sso; Secure; Path=/",
        },
    )
    routes[("GET", "www.volkskrant.nl", "/")] = httpx.Response(200, text=html(marker))
    routes[("GET", "www.ad.nl", "/login")] = httpx.Response(
        302, headers={"Location": "https://login.dpgmedia.nl/continue"}
    )

    def continue_login(request):
        assert "dpg=test-sso" in request.headers.get("cookie", "")
        return httpx.Response(302, headers={"Location": "https://www.ad.nl/"})

    routes[("GET", "login.dpgmedia.nl", "/continue")] = continue_login
    routes[("GET", "www.ad.nl", "/")] = httpx.Response(200, text=html(marker))
    adapter = publishers.PUBLISHERS["dpg"]
    with net.Session() as session:
        adapter.login(session, EMAIL, SECRET)
    assert [r.url.host for r in calls if r.method == "POST"] == ["login.dpgmedia.nl"]


def fd_site(routes, *, extra=""):
    login_form = (
        '<form id="loginForm" action="https://login.fdmg.nl/auth/realms/fd/login-actions/'
        'authenticate?session_code=s1" method="post">'
        '<input id="username" name="username" type="email" value="">{}</form>'
    )
    routes[("GET", "fd.nl", "/login")] = httpx.Response(
        302,
        headers={
            "Location": "https://login.fdmg.nl/auth/realms/fd/protocol/openid-connect/auth?x=1"
        },
    )
    routes[("GET", "login.fdmg.nl", "/auth/realms/fd/protocol/openid-connect/auth")] = (
        httpx.Response(200, text=html(login_form.format("")))
    )

    def authenticate(request):
        data = parse_qs(request.content.decode())
        if "password" not in data:
            return httpx.Response(
                200,
                text=html(login_form.format('<input name="password" type="password">' + extra)),
            )
        return httpx.Response(
            302, headers={"Location": "https://fd.nl/login/oauth2/code/login?code=c1&state=s"}
        )

    routes[("POST", "login.fdmg.nl", "/auth/realms/fd/login-actions/authenticate")] = authenticate
    routes[("GET", "fd.nl", "/login/oauth2/code/login")] = httpx.Response(
        302, headers={"Location": "/", "Set-Cookie": "SESSION=fd-sessie; Path=/"}
    )
    routes[("GET", "fd.nl", "/")] = lambda r: httpx.Response(
        200,
        text=html(
            '<a href="/logout">Uitloggen</a>'
            if "SESSION=fd-sessie" in r.headers.get("cookie", "")
            else "<p>Home</p>",
            html_class="home"
            if "SESSION=fd-sessie" in r.headers.get("cookie", "")
            else "home upsell-login",
        ),
    )


def test_fd_two_step_login_and_extra_checks_are_not_bypassed(web):
    routes, calls = web
    fd_site(routes)
    adapter = publishers.PUBLISHERS["fd"]
    with net.Session() as session:
        adapter.login(session, EMAIL, SECRET)
        assert any(c["name"] == "SESSION" for c in session.cookies())
    posts = [c for c in calls if c.method == "POST"]
    assert [sorted(parse_qs(c.content.decode())) for c in posts] == [
        ["username"],
        ["password", "username"],
    ]

    for extra in (
        '<div class="g-recaptcha" data-sitekey="x"></div>',
        '<input name="otp" autocomplete="one-time-code">',
    ):
        fd_site(routes, extra=extra)
        calls.clear()
        with net.Session() as session, pytest.raises(publishers.LoginError) as error:
            adapter.login(session, EMAIL, SECRET)
        assert error.value.code == "challenge"
        assert not any(
            "password" in parse_qs(c.content.decode()) for c in calls if c.method == "POST"
        )


def test_bot_walls_and_foreign_form_targets(web):
    routes, calls = web
    routes[("GET", "www.volkskrant.nl", "/login")] = httpx.Response(
        406, text="<title>Inlogpoging geblokkeerd</title><div class='bot-manager_wrapper'></div>"
    )
    with net.Session() as session, pytest.raises(publishers.LoginError) as error:
        publishers.PUBLISHERS["dpg"].login(session, EMAIL, SECRET)
    assert error.value.code == "blocked"
    routes[("GET", "accounts.ft.com", "/login")] = httpx.Response(
        200,
        text=html(
            '<script src="https://js.hcaptcha.com/1/api.js"></script>'
            '<form method="POST"><input type="email" name="email"></form>'
        ),
    )
    with net.Session() as session, pytest.raises(publishers.LoginError) as error:
        publishers.PUBLISHERS["ft"].login(session, EMAIL, SECRET)
    assert error.value.code == "challenge"
    # A login form that posts somewhere else never receives the password.
    routes[("GET", "www.ftm.nl", "/inloggen")] = httpx.Response(
        200,
        text=html(
            '<form action="https://verzamel.example.com/x" method="post">'
            '<input name="_username" type="email"><input name="_password" type="password"></form>'
        ),
    )
    with net.Session() as session, pytest.raises(publishers.LoginError) as error:
        publishers.PUBLISHERS["ftm"].login(session, EMAIL, SECRET)
    assert error.value.code == "changed"
    assert not any(c.url.host == "verzamel.example.com" for c in calls)


def test_post_redirect_does_not_forward_login_data(web):
    routes, calls = web
    routes[("POST", "fd.nl", "/login")] = httpx.Response(
        307, headers={"Location": "https://login.fdmg.nl/ander-formulier"}
    )
    with net.Session() as session, pytest.raises(net.FetchError) as error:
        session.post(
            "https://fd.nl/login", data={"password": SECRET}, allowed=publishers.Fd().allowed
        )
    assert error.value.code == "denied"
    assert len(calls) == 1


def test_pacer_keeps_seconds_between_requests_per_site():
    clock, slept = [100.0], []
    pacer = net.Pacer(interval=3.0, clock=lambda: clock[0], sleep=slept.append)
    pacer.wait("www.volkskrant.nl")
    pacer.wait("login2.volkskrant.nl")  # same site
    pacer.wait("nos.nl")  # another site: no wait
    pacer.wait("www.volkskrant.nl")
    assert slept == [3.0, 6.0]
    clock[0] = 120.0
    pacer.wait("www.volkskrant.nl")
    assert slept == [3.0, 6.0]


# ---------- API: sealed logins, fetching, re-login ----------


def test_login_is_sealed_never_returned_and_not_in_export_or_logs(
    client, login, sealed, web, caplog
):
    caplog.set_level(logging.DEBUG)
    routes, _ = web
    ftm_site(routes)
    login()
    listing = client.get("/api/reading/logins").json()
    assert listing["configured"] is True
    assert {"dpg", "fd", "ftm", "ft"} <= {p["publisher"] for p in listing["publishers"]}
    assert (
        client.put(
            "/api/reading/logins/nos", json={"email": EMAIL, "password": SECRET}, headers=ORIGIN
        ).status_code
        == 404
    )
    saved = client.put(
        "/api/reading/logins/ftm", json={"email": EMAIL, "password": SECRET}, headers=ORIGIN
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["status_text"] == "Ingesteld"
    assert "account_hint" not in saved.json()
    tested = client.post("/api/reading/logins/ftm/test", headers=ORIGIN)
    assert tested.status_code == 200 and tested.json()["state"] == "ok", tested.text
    assert tested.json()["status_text"] == "Ingelogd"
    again = client.post("/api/reading/logins/ftm/test", headers=ORIGIN)
    assert again.status_code == 429
    for response in (saved, tested, client.get("/api/reading/logins")):
        assert SECRET not in response.text and EMAIL not in response.text
        assert "lid-123" not in response.text
    with SessionLocal() as db:
        row = db.scalar(select(ReadingLogin))
        assert SECRET not in row.credentials_ciphertext and EMAIL not in row.credentials_ciphertext
        assert row.session_ciphertext and "lid-123" not in row.session_ciphertext
        export = privacy_export(db, OWNER)
        dumped = json.dumps(export["reading_logins"], default=str)
        assert SECRET not in dumped and "ciphertext" not in dumped
        assert export["reading_logins"] == [{"publisher": "ftm", "configured": True}]
    assert SECRET not in caplog.text and "lid-123" not in caplog.text
    # Saving needs the latest version; removing forgets credentials and cookies.
    version = saved.json()["version"]
    assert (
        client.put(
            "/api/reading/logins/ftm",
            json={"email": EMAIL, "password": "nieuw"},
            headers=ORIGIN,
        ).status_code
        == 409
    )
    assert (
        client.delete(f"/api/reading/logins/ftm?version={version}", headers=ORIGIN).status_code
        == 204
    )
    with SessionLocal() as db:
        assert db.scalar(select(ReadingLogin)) is None


def test_without_key_no_login_is_stored(client, login, monkeypatch):
    monkeypatch.setattr(get_settings(), "reading_encryption_key", SecretStr(""))
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr(""))
    login()
    response = client.put(
        "/api/reading/logins/fd", json={"email": EMAIL, "password": SECRET}, headers=ORIGIN
    )
    assert response.status_code == 503
    assert "niet ingesteld" in response.json()["error"]["message"]
    assert client.get("/api/reading/logins").json()["configured"] is False


def test_fallback_key_stays_readable_after_setting_dedicated_key(monkeypatch):
    from app.reading.security import SealError, seal, unseal

    settings = get_settings()
    monkeypatch.setattr(settings, "reading_encryption_key", SecretStr(""))
    monkeypatch.setattr(settings, "secret_key", SecretStr("fictief-testmateriaal-" * 2))
    value = seal({"password": SECRET}, OWNER, "login:test:credentials")
    monkeypatch.setattr(settings, "reading_encryption_key", SecretStr(KEY))
    assert unseal(value, OWNER, "login:test:credentials") == {"password": SECRET}
    with pytest.raises(SealError):
        unseal(value, "other-owner", "login:test:credentials")


def test_replacing_a_login_while_it_is_tested_keeps_new_credentials(
    client, login, sealed, monkeypatch
):
    login()
    saved = client.put(
        "/api/reading/logins/ftm", json={"email": EMAIL, "password": SECRET}, headers=ORIGIN
    )
    assert saved.status_code == 200

    def replace_during_network(session, email, password):
        # The login row must be unlocked while the adapter is contacting the publisher.
        with SessionLocal() as other:
            if other.bind.dialect.name == "postgresql":
                other.execute(text("SET LOCAL lock_timeout = '2s'"))
            other.execute(update(ReadingLogin).values(version=2, lease_until=None))
            other.commit()

    monkeypatch.setattr(publishers.PUBLISHERS["ftm"], "login", replace_during_network)
    tested = client.post("/api/reading/logins/ftm/test", headers=ORIGIN)
    assert tested.status_code == 409
    with SessionLocal() as db:
        row = db.scalar(select(ReadingLogin))
        assert row.version == 2 and row.session_ciphertext is None and row.status == "new"


def test_expired_session_logs_in_again_once_and_text_is_sealed(client, login, sealed, web):
    routes, calls = web
    usernames = []
    ftm_site(routes, logins=usernames)
    login()
    client.put("/api/reading/logins/ftm", json={"email": EMAIL, "password": SECRET}, headers=ORIGIN)
    with SessionLocal() as db:
        article_id, _ = add_article(db, "https://www.ftm.nl/artikelen/onderzoek", source_name="FTM")
        row = db.scalar(select(ReadingLogin))
        # An old session the site no longer accepts.
        from app.reading.security import seal

        row.session_ciphertext = seal(
            [{"name": "ftm_session", "value": "verlopen", "domain": "www.ftm.nl", "path": "/"}],
            OWNER,
            fulltext.session_context(row),
        )
        row.status = "ok"
        db.commit()
    response = client.post(
        f"/api/reading/articles/{article_id}/fulltext", json={"force": True}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    body = response.json()["body"]
    assert body["status"] == "full" and body["blocks"][0]["type"] == "p"
    assert body["minutes"] >= 1 and body["reason"] is None
    assert usernames == [EMAIL]  # logged in exactly once
    with SessionLocal() as db:
        article = db.get(ReadingArticle, article_id)
        assert article.body_status == "full" and "Alinea0" not in article.body_ciphertext
        assert article.body_words > 100
        row = db.scalar(select(ReadingLogin))
        assert row.status == "ok" and row.last_success_at is not None
        cookies = fulltext.unseal(row.session_ciphertext, OWNER, fulltext.session_context(row))
        assert {"ftm_session": "lid-123"}.items() <= {
            c["name"]: c["value"] for c in cookies
        }.items()
        export = privacy_export(db, OWNER)
        assert "body_ciphertext" not in export["reading_articles"][0]
    detail = client.get(f"/api/reading/articles/{article_id}").json()
    assert detail["body"]["status"] == "full" and detail["full_text"] is True


def test_free_source_without_login_and_reasons_for_paid(client, login, sealed, web):
    routes, _ = web
    routes[("GET", "nos.nl", "/artikel/1-fictief")] = httpx.Response(
        200, text=html(f"<main><div class='storyTell'>{paragraphs(5)}</div></main>")
    )
    routes[("GET", "fd.nl", "/economie/1/fictief")] = httpx.Response(
        200,
        text=html(
            '<div class="article-content"><h1>Kop</h1></div>',
            html_class="article no-access upsell-login",
        ),
    )
    login()
    with SessionLocal() as db:
        nos_id, _ = add_article(db, "https://nos.nl/artikel/1-fictief", source_name="NOS")
        fd_id, _ = add_article(db, "https://fd.nl/economie/1/fictief", source_name="FD")
    nos = client.post(f"/api/reading/articles/{nos_id}/fulltext", json={}, headers=ORIGIN).json()
    assert nos["body"]["status"] == "full" and nos["body"]["publisher"] == "NOS"
    fd = client.post(f"/api/reading/articles/{fd_id}/fulltext", json={}, headers=ORIGIN).json()
    assert fd["body"]["status"] == "login" and fd["body"]["blocks"] is None
    assert fd["body"]["reason"] == "Niet ingelogd bij FD"
    assert fd["summary"] == "De intro uit de feed." and fd["url"].startswith("https://fd.nl/")
    # Without a new login the scheduled run does not try again.
    with SessionLocal() as db:
        assert fulltext.candidates(db, utcnow()) == []


def test_later_reading_fetches_after_commit_and_serves_a_raster_image(
    client, login, sealed, web, monkeypatch
):
    routes, _ = web
    routes[("GET", "nos.nl", "/artikel/later")] = httpx.Response(
        200,
        text=html(
            f"<main>{paragraphs(4)}"
            '<figure><img src="/voorbeeld.png?tracker=1"><figcaption>Bijschrift</figcaption>'
            "</figure></main>"
        ),
    )
    login()
    with SessionLocal() as db:
        article_id, _ = add_article(db, "https://nos.nl/artikel/later", source_name="NOS")
    address = f"/api/reading/articles/{article_id}"
    saved = client.post(f"{address}/state", json={"action": "save", "version": 1}, headers=ORIGIN)
    assert saved.status_code == 200 and saved.json()["saved"]
    detail = client.get(address).json()
    [image] = [block for block in detail["body"]["blocks"] if block["type"] == "img"]
    assert image["src"].startswith(f"{address}/images/") and image["caption"] == "Bijschrift"

    def image_download(url, **options):
        assert url == "https://nos.nl/voorbeeld.png"
        assert options["https_only"] and options["limit"] == 5_000_000
        buffer = BytesIO()
        Image.new("RGB", (100, 60)).save(buffer, format="PNG")
        return net.Page(url, buffer.getvalue(), "image/png", None, None)

    monkeypatch.setattr(net, "download", image_download)
    fetched = client.get(image["src"])
    assert fetched.status_code == 200 and fetched.headers["content-type"] == "image/png"


def test_teletext_fetches_full_text_and_checks_reused_page_identity(client, login, sealed, web):
    routes, _ = web
    article_body = words(105)
    routes[("GET", "teletekst-data.nos.nl", "/json/123")] = httpx.Response(
        200, json={"content": f"<pre>Een fictief artikel\n{article_body}</pre>"}
    )
    routes[("GET", "teletekst-data.nos.nl", "/json/124")] = httpx.Response(
        200, json={"content": "<pre>Een ander artikel staat nu op deze pagina</pre>"}
    )
    login()
    with SessionLocal() as db:
        article_id, _ = add_article(db, "https://nos.nl/teletekst#123", kind="teletext")
        old_id, _ = add_article(db, "https://nos.nl/teletekst#124", kind="teletext")
        assert fulltext.fetch_now(db, OWNER, article_id) == "full"
        assert fulltext.body_of(db.get(ReadingArticle, article_id))[0]["text"] == article_body
        assert fulltext.fetch_now(db, OWNER, old_id) == "missing"


def test_scheduled_run_fetches_top_and_saved_with_a_maximum(client, login, sealed, web):
    routes, calls = web
    routes[("GET", "nos.nl", "*")] = httpx.Response(200, text=html(f"<main>{paragraphs(4)}</main>"))
    login()
    with SessionLocal() as db:
        ids = [
            add_article(db, f"https://nos.nl/artikel/{i}", source_name=f"NOS{i}")[0]
            for i in range(8)
        ]
        old_saved, _ = add_article(
            db, "https://nos.nl/artikel/bewaard", source_name="NOS-b", saved=True
        )
        db.execute(
            update(ReadingArticle)
            .where(ReadingArticle.id == old_saved)
            .values(published_at=utcnow() - timedelta(days=10))
        )
        db.commit()
        summary = fulltext.run(db, limit=3)
        assert summary == {"articles": 3, "full": 3, "failed": 0}
        done = {
            a.id
            for a in db.scalars(select(ReadingArticle).where(ReadingArticle.body_status == "full"))
        }
        assert old_saved in done  # saved articles go first
        summary = fulltext.run(db)
        assert summary["full"] == 6 and set(ids) | {old_saved} == {
            a.id
            for a in db.scalars(select(ReadingArticle).where(ReadingArticle.body_status == "full"))
        }
        assert fulltext.run(db)["articles"] == 0  # nothing twice


def test_scoping_cleanup_notifications_and_source_removal(client, login, sealed, web):
    routes, _ = web
    routes[("GET", "nos.nl", "*")] = httpx.Response(200, text=html(f"<main>{paragraphs(4)}</main>"))
    login()
    client.put("/api/reading/logins/fd", json={"email": EMAIL, "password": SECRET}, headers=ORIGIN)
    with SessionLocal() as db:
        article_id, _ = add_article(db, "https://nos.nl/artikel/eigen", source_name="NOS")
        saved_id, _ = add_article(
            db, "https://nos.nl/artikel/later", source_name="NOS2", saved=True
        )
        fulltext.fetch_now(db, OWNER, article_id)
        fulltext.fetch_now(db, OWNER, saved_id)
        db.add(
            User(
                id="reader-other",
                email="ander@example.com",
                name="Ander",
                password_hash=hasher.hash("another-test-passphrase"),
            )
        )
        db.commit()
        # Another owner's id does nothing.
        assert fulltext.fetch_now(db, "reader-other", article_id) is None
    client.post("/api/auth/logout", headers=ORIGIN)
    client.cookies.clear()
    login(email="ander@example.com", password="another-test-passphrase")
    assert client.get(f"/api/reading/articles/{article_id}").status_code == 404
    assert (
        client.post(
            f"/api/reading/articles/{article_id}/fulltext", json={}, headers=ORIGIN
        ).status_code
        == 404
    )
    assert all(not p["configured"] for p in client.get("/api/reading/logins").json()["publishers"])
    assert client.post("/api/reading/logins/fd/test", headers=ORIGIN).status_code == 404

    # A login failing for more than a day becomes a notification.
    with SessionLocal() as db:
        row = db.scalar(select(ReadingLogin).where(ReadingLogin.user_id == OWNER))
        fulltext.record_login(row, "credentials", utcnow() - timedelta(hours=30))
        db.commit()
        notes = fulltext.failing_login_alerts(db, OWNER, utcnow())
        assert len(notes) == 1 and notes[0]["title"] == "Inloggen bij FD lukt al een dag niet"
        assert notes[0]["url"] == "/instellingen"
        row.failing_since = utcnow() - timedelta(hours=2)
        db.commit()
        assert not fulltext.failing_login_alerts(db, OWNER, utcnow())

        # After 30 days the text goes with the article; saved articles keep theirs.
        db.execute(
            update(ReadingArticle).values(
                published_at=utcnow() - timedelta(days=40), fetched_at=utcnow() - timedelta(days=40)
            )
        )
        db.commit()
        assert cleanup(db, utcnow()) == 1
        kept = db.scalar(select(ReadingArticle))
        assert kept.id == saved_id and fulltext.body_of(kept)

    # Removing the last FD source removes the FD login with its cookies.
    client.post("/api/auth/logout", headers=ORIGIN)
    client.cookies.clear()
    login()
    source = client.post("/api/reading/sources", json={"catalog_key": "fd"}, headers=ORIGIN).json()
    removed = client.delete(
        f"/api/reading/sources/{source['id']}?version={source['version']}", headers=ORIGIN
    )
    assert removed.status_code == 204
    with SessionLocal() as db:
        assert db.scalar(select(ReadingLogin).where(ReadingLogin.user_id == OWNER)) is None


# ---------- Newspapers that open in their own app ----------


def test_login_output_marks_browser_only_papers(client, login, sealed):
    login()
    listing = {p["publisher"]: p for p in client.get("/api/reading/logins").json()["publishers"]}
    for key in ("dpg", "ft"):
        item = listing[key]
        assert item["browser_only"] is True and item["state"] == "external"
        assert item["status_text"] == "Opent in eigen app"
        assert item["configured"] is False and item["note"]
    for key in ("fd", "ftm"):
        item = listing[key]
        assert item["browser_only"] is False and item["state"] == "none"
        assert item["status_text"] == "Niet ingesteld" and item["note"]
    assert "gratis" in listing["dpg"]["note"].lower()
    # An older saved login stays visible so it can be removed, but the paper still opens in its app.
    with SessionLocal() as db:
        db.add(ReadingLogin(user_id=OWNER, publisher="dpg", credentials_ciphertext="x", version=1))
        db.commit()
    old = next(
        p for p in client.get("/api/reading/logins").json()["publishers"] if p["publisher"] == "dpg"
    )
    assert old["configured"] is True and old["browser_only"] is True
    assert old["state"] == "external" and old["status_text"] == "Opent in eigen app"
    assert (
        client.delete(
            f"/api/reading/logins/dpg?version={old['version']}", headers=ORIGIN
        ).status_code
        == 204
    )


def test_claim_never_logs_in_again_for_browser_only_papers(client, login, sealed, web):
    login()
    with SessionLocal() as db:
        vk, _ = add_article(
            db, "https://www.volkskrant.nl/binnenland/voorbeeld~b1/", source_name="VK"
        )
        fd, _ = add_article(db, "https://fd.nl/economie/1-voorbeeld", source_name="FD")
        for key in ("dpg", "fd"):
            row = ReadingLogin(
                user_id=OWNER,
                publisher=key,
                credentials_ciphertext="",
                version=1,
                status="ok",
            )
            db.add(row)
            db.flush()
            row.credentials_ciphertext = fulltext.seal(
                {"email": EMAIL, "password": SECRET},
                OWNER,
                fulltext.credentials_context(row),
            )
        db.commit()
        dpg = db.scalar(select(ReadingLogin).where(ReadingLogin.publisher == "dpg"))
        dpg.session_ciphertext = fulltext.seal(
            {"oud": "cookie"}, OWNER, fulltext.session_context(dpg)
        )
        db.commit()
        now = utcnow()
        browser_only = fulltext.claim(db, vk, OWNER, now, force=True)
        assert browser_only.adapter.key == "dpg" and browser_only.relogin is False
        # An older login of a browser-only paper stays unused: no cookies, no credentials.
        assert browser_only.cookies is None and browser_only.password is None
        normal = fulltext.claim(db, fd, OWNER, now, force=True)
        assert normal.adapter.key == "fd" and normal.relogin is True


def test_article_detail_does_not_offer_fetching_when_the_app_is_the_way(
    client, login, sealed, web
):
    _, calls = web
    login()
    with SessionLocal() as db:
        vk, _ = add_article(db, "https://www.volkskrant.nl/binnenland/voorbeeld~b1/")
        ft, _ = add_article(db, "https://www.ft.com/content/voorbeeld", source_name="FT")
        nos, _ = add_article(db, "https://nos.nl/artikel/2-voorbeeld", source_name="NOS")
        db.execute(
            update(ReadingArticle).where(ReadingArticle.id == vk).values(body_status="teaser")
        )
        db.commit()
    detail = client.get(f"/api/reading/articles/{vk}").json()
    assert detail["opens_externally"] is True and detail["body"]["can_fetch"] is False
    assert detail["body"]["reason"] == "Opent in de app of browser van DPG Media"
    detail = client.get(f"/api/reading/articles/{ft}").json()
    assert detail["opens_externally"] is True and detail["body"]["can_fetch"] is False
    assert client.get(f"/api/reading/articles/{nos}").json()["body"]["can_fetch"] is True
    assert not calls


def test_candidates_skip_financial_times_and_ignore_browser_only_login_alerts(
    client, login, sealed, web
):
    login()
    with SessionLocal() as db:
        add_article(db, "https://www.ft.com/content/voorbeeld", source_name="FT", saved=True)
        nos, _ = add_article(db, "https://nos.nl/artikel/3-voorbeeld", source_name="NOS")
        db.add(
            ReadingLogin(
                user_id=OWNER,
                publisher="dpg",
                credentials_ciphertext="x",
                version=1,
                status="failed",
                failing_since=utcnow() - timedelta(days=3),
            )
        )
        db.commit()
        picked = fulltext.candidates(db, utcnow())
        assert [article_id for _, article_id, _ in picked] == [nos]
        assert fulltext.failing_login_alerts(db, OWNER) == []


# ---------- Liveblogs ----------


def test_extract_turns_liveblog_time_stamps_into_updates():
    updates = "".join(
        f'<div class="update"><time datetime="2026-12-06T1{i}:0{i}:00+01:00">1{i}:0{i}</time>'
        f"<h2>Update {i}</h2><p>{words(30, f'Bericht{i}')}.</p></div>"
        for i in range(4)
    )
    page = html(f"<main><article><p>{words(40, 'Intro')}.</p>{updates}</article></main>")
    found = extract.extract(page, "https://nos.nl/liveblog/2500001-voorbeeld")
    kinds = [b["type"] for b in found.blocks]
    assert kinds == ["p"] + ["time", "h", "p"] * 4
    assert found.blocks[1] == {"type": "time", "text": "10:00", "at": "2026-12-06T10:00:00+01:00"}
    assert extract.has_live_updates(found.blocks)


def test_extract_recognises_lone_and_leading_time_stamps():
    page = html(
        "<main><article>"
        f"<p>{words(40, 'Intro')}.</p>"
        f"<div><span>14:32</span></div><p>{words(30, 'Een')}.</p>"
        f"<p><strong>13.05 uur</strong> {words(30, 'Twee')}.</p>"
        f"<ul><li><p><time>vandaag 12:10</time></p><p>{words(30, 'Drie')}.</p></li></ul>"
        "</article></main>"
    )
    found = extract.extract(page, "https://www.nu.nl/liveblog/1-voorbeeld")
    times = [b["text"] for b in found.blocks if b["type"] == "time"]
    assert times == ["14:32", "13.05 uur", "vandaag 12:10"]
    second = found.blocks[found.blocks.index({"type": "time", "text": "13.05 uur"}) + 1]
    assert second["type"] == "p" and second["text"].startswith("Twee")


def test_extract_leaves_ordinary_articles_without_time_blocks():
    page = html(
        "<main><article>"
        '<p><time datetime="2026-12-06T10:00:00+01:00">6 dec 10:00</time></p>'
        f"<p>{words(40, 'Het')}.</p><p>Om 14:32 begon het debat over {words(30, 'de')}.</p>"
        f"<p>10.000 mensen kwamen kijken, {words(30, 'en')}.</p>"
        "</article></main>"
    )
    found = extract.extract(page, "https://www.example.nl/a")
    assert not any(b["type"] == "time" for b in found.blocks)
    assert not extract.has_live_updates(found.blocks)


def test_extract_uses_json_ld_liveblog_updates():
    page = html(
        f"<main><p>{words(30, 'Korte')}.</p></main>",
        head=ld({
            "@context": "https://schema.org",
            "@type": "LiveBlogPosting",
            "description": "De storm trekt vandaag over het land.",
            "liveBlogUpdate": [
                {"@type": "BlogPosting", "headline": "Code oranje",
                 "datePublished": "2026-12-06T15:10:00+01:00",
                 "articleBody": "Het KNMI geeft code oranje af.\n\nTreinen rijden minder."},
                {"@type": "BlogPosting", "headline": "Bomen omgewaaid",
                 "datePublished": "2026-12-06T14:20:00+01:00",
                 "articleBody": "In het oosten zijn bomen omgewaaid."},
                {"@type": "BlogPosting", "headline": "", "articleBody": ""},
                "geen update",
            ],
        }),
    )
    found = extract.extract(page, "https://nos.nl/liveblog/2500001-voorbeeld")
    assert found.blocks == [
        {"type": "p", "text": "De storm trekt vandaag over het land."},
        {"type": "time", "text": "", "at": "2026-12-06T15:10:00+01:00"},
        {"type": "h", "text": "Code oranje"},
        {"type": "p", "text": "Het KNMI geeft code oranje af."},
        {"type": "p", "text": "Treinen rijden minder."},
        {"type": "time", "text": "", "at": "2026-12-06T14:20:00+01:00"},
        {"type": "h", "text": "Bomen omgewaaid"},
        {"type": "p", "text": "In het oosten zijn bomen omgewaaid."},
    ]


@pytest.mark.parametrize("oldest_first", [True, False])
def test_liveblog_keeps_the_newest_updates_when_cutting(oldest_first):
    """T08: 151 updates, oldest or newest first: the newest stay, the oldest is dropped."""
    updates = [
        {"@type": "BlogPosting", "headline": f"Update {n}",
         "datePublished": f"2026-12-06T{8 + n // 60:02d}:{n % 60:02d}:00+01:00",
         "articleBody": f"Bericht nummer {n}."}
        for n in range(151)
    ]
    if not oldest_first:
        updates.reverse()
    page = html(
        f"<main><p>{words(30, 'Korte')}.</p></main>",
        head=ld({"@context": "https://schema.org", "@type": "LiveBlogPosting",
                 "liveBlogUpdate": updates}),
    )
    found = extract.extract(page, "https://nos.nl/liveblog/2500002-voorbeeld")
    headlines = [b["text"] for b in found.blocks if b["type"] == "h"]
    # The block limit cuts as well; what stays is always the newest run, newest first.
    numbers = [int(text.split()[1]) for text in headlines]
    assert numbers == list(range(150, 150 - len(numbers), -1))
    assert 100 < len(numbers) <= extract.MAX_LIVE_UPDATES


def test_liveblog_without_all_times_turns_rising_order_around():
    updates = [
        {"@type": "BlogPosting", "headline": "Eerste", "articleBody": "Begin.",
         "datePublished": "2026-12-06T09:00:00+01:00"},
        {"@type": "BlogPosting", "headline": "Zonder tijd", "articleBody": "Tussendoor."},
        {"@type": "BlogPosting", "headline": "Tweede", "articleBody": "Later.",
         "datePublished": "2026-12-06T10:00:00+01:00"},
        {"@type": "BlogPosting", "headline": "Derde", "articleBody": "Laatst.",
         "datePublished": "2026-12-06T11:00:00+01:00"},
    ]
    found = extract.extract(
        html(f"<main><p>{words(30, 'Korte')}.</p></main>",
             head=ld({"@type": "LiveBlogPosting", "liveBlogUpdate": updates})),
        "https://nos.nl/liveblog/2500003-voorbeeld",
    )
    assert [b["text"] for b in found.blocks if b["type"] == "h"] == [
        "Derde", "Tweede", "Zonder tijd", "Eerste",
    ]


def test_browser_only_papers_refuse_saving_and_testing_a_login(client, login, sealed, web):
    _, calls = web
    login()
    for key in ("dpg", "ft"):
        saved = client.put(
            f"/api/reading/logins/{key}",
            json={"email": EMAIL, "password": SECRET, "version": None},
            headers=ORIGIN,
        )
        assert saved.status_code == 409
        assert "blokkeert automatisch inloggen" in saved.json()["detail"]
        tested = client.post(f"/api/reading/logins/{key}/test", headers=ORIGIN)
        assert tested.status_code == 409
    with SessionLocal() as db:
        assert db.scalar(select(ReadingLogin)) is None
    assert not calls


def test_failed_liveblog_refresh_keeps_text_and_says_how_old_it_is(client, login, sealed, web):
    """T02: a failed update keeps the good text, but the reader learns that it is stale."""
    routes, _ = web
    url = "https://nos.nl/liveblog/2500004-storm"
    updates = [
        {"@type": "BlogPosting", "headline": f"Update {n}",
         "articleBody": f"Bericht {n}: " + " ".join(["storm"] * 60) + ".",
         "datePublished": f"2026-12-06T1{n}:00:00+01:00"}
        for n in range(3)
    ]
    routes[("GET", "nos.nl", "/liveblog/2500004-storm")] = httpx.Response(200, text=html(
        f"<main>{paragraphs(2)}</main>",
        head=ld({"@type": "LiveBlogPosting", "liveBlogUpdate": updates}),
    ))
    login()
    with SessionLocal() as db:
        article_id, _ = add_article(db, url, source_name="NOS")
    address = f"/api/reading/articles/{article_id}"
    first = client.post(f"{address}/fulltext", json={"force": True}, headers=ORIGIN).json()
    assert first["body"]["status"] == "full" and first["liveblog"] is True, first["body"]
    assert first["body"]["stale"] is False and first["body"]["updated_at"]
    saved_at = first["body"]["updated_at"]

    routes[("GET", "nos.nl", "/liveblog/2500004-storm")] = httpx.Response(503, text="Storing")
    second = client.post(f"{address}/fulltext", json={"force": True}, headers=ORIGIN).json()
    assert second["body"]["status"] == "full"
    assert [b["text"] for b in second["body"]["blocks"] if b["type"] == "h"][0] == "Update 2"
    assert second["body"]["stale"] is True
    assert second["body"]["updated_at"] == saved_at
    with SessionLocal() as db:
        row = db.get(ReadingArticle, article_id)
        assert row.body_error and row.body_status == "full"

    # The next successful update clears the warning.
    routes[("GET", "nos.nl", "/liveblog/2500004-storm")] = httpx.Response(200, text=html(
        f"<main>{paragraphs(2)}</main>",
        head=ld({"@type": "LiveBlogPosting", "liveBlogUpdate": updates[:2]}),
    ))
    third = client.post(f"{address}/fulltext", json={"force": True}, headers=ORIGIN).json()
    assert third["body"]["stale"] is False and third["body"]["updated_at"] >= saved_at


def test_image_addresses_change_with_the_photo_and_list_copies_are_smaller(
    client, login, sealed, monkeypatch
):
    """T09/T10: a replaced photo gets a new address (an old one gives 404); size=thumb and
    size=lead give a smaller WebP copy, a small original stays as it is."""
    login()
    with SessionLocal() as db:
        article_id, _ = add_article(db, "https://nos.nl/artikel/foto", source_name="NOS")
        row = db.get(ReadingArticle, article_id)
        row.image_url = "https://cdn.example.nl/eerste.jpg"
        db.commit()
    items = client.get("/api/reading/articles?view=latest").json()["items"]
    old_src = items[0]["image_url"]
    assert old_src.startswith(f"/api/reading/articles/{article_id}/images/cover?v=")
    sizes = {"https://cdn.example.nl/eerste.jpg": (2400, 1600),
             "https://cdn.example.nl/tweede.jpg": (2000, 1000),
             "https://cdn.example.nl/klein.jpg": (120, 80)}

    def fake_download(url, **options):
        buf = BytesIO()
        Image.new("RGB", sizes[url], (200, 80, 40)).save(buf, format="JPEG", quality=95)
        return net.Page(url, buf.getvalue(), "image/jpeg", None, None)

    monkeypatch.setattr(net, "download", fake_download)
    full = client.get(old_src)
    assert full.status_code == 200 and full.headers["content-type"] == "image/jpeg"
    thumb = client.get(old_src + "&size=thumb")
    assert thumb.headers["content-type"] == "image/webp" and len(thumb.content) < len(full.content)
    with Image.open(BytesIO(thumb.content)) as pic:
        assert min(pic.size) == 264 and pic.size == (396, 264)
    lead = client.get(old_src + "&size=lead")
    with Image.open(BytesIO(lead.content)) as pic:
        assert pic.size == (1200, 800)
    assert client.get(old_src + "&size=groot").status_code == 422

    with SessionLocal() as db:
        db.get(ReadingArticle, article_id).image_url = "https://cdn.example.nl/tweede.jpg"
        db.commit()
    new_src = client.get("/api/reading/articles?view=latest").json()["items"][0]["image_url"]
    assert new_src != old_src
    assert client.get(old_src).status_code == 404
    assert client.get(new_src).status_code == 200

    with SessionLocal() as db:
        db.get(ReadingArticle, article_id).image_url = "https://cdn.example.nl/klein.jpg"
        db.commit()
    small_src = client.get("/api/reading/articles?view=latest").json()["items"][0]["image_url"]
    small = client.get(small_src + "&size=thumb")
    assert small.status_code == 200 and small.headers["content-type"] == "image/jpeg"


def test_json_ld_uses_the_article_of_this_page_not_a_related_one():
    """T06: a short main article with a long related one: text, photo and access come from
    the main article only."""
    related = {
        "@type": "NewsArticle", "headline": "Ander verhaal met veel tekst",
        "url": "https://www.example.nl/nieuws/ander-verhaal",
        "articleBody": words(400, "Gerelateerd"), "isAccessibleForFree": False,
        "image": "https://cdn.example.nl/ander.jpg",
    }
    main = {
        "@type": "NewsArticle", "headline": "Gemeente opent nieuwe brug over de rivier",
        "mainEntityOfPage": {"@id": "https://example.nl/nieuws/nieuwe-brug/"},
        "articleBody": words(120, "Hoofd"), "isAccessibleForFree": True,
        "image": "https://cdn.example.nl/brug.jpg",
    }
    page = html(
        f"<main><p>{words(120, 'Hoofd')}.</p></main>",
        head='<link rel="canonical" href="https://www.example.nl/nieuws/nieuwe-brug">'
        + ld({"@graph": [related, main]}),
    )
    found = extract.extract(page, "https://www.example.nl/nieuws/nieuwe-brug?utm=x")
    text = " ".join(b["text"] for b in found.blocks if b["type"] == "p")
    assert "Gerelateerd" not in text and "Hoofd" in text
    assert found.image == "https://cdn.example.nl/brug.jpg"
    assert found.free is True

    # Without addresses the headline decides; with nothing to go on, all items count as before.
    by_title = html(
        "<main></main>",
        head='<meta property="og:title" content="Gemeente opent nieuwe brug over de rivier">'
        + ld([{**related, "url": None}, {**main, "mainEntityOfPage": None}]),
    )
    soup = extract.BeautifulSoup(by_title, "html.parser")
    items = extract.ld_items(soup)
    assert [i["headline"] for i in extract.main_items(items, soup, "https://x.nl/a")] == [
        main["headline"]
    ]
    unknown = html("<main></main>", head=ld([{**related, "url": None},
                                              {**main, "mainEntityOfPage": None}]))
    soup = extract.BeautifulSoup(unknown, "html.parser")
    assert len(extract.main_items(extract.ld_items(soup), soup, "https://x.nl/a")) == 2


def test_long_paragraphs_and_lists_are_split_not_cut_and_short_blocks_stay():
    """T07: nothing that counts as read is cut away."""
    sentence = "De gemeente bouwt een nieuwe brug over de rivier bij het centrum. "
    long_text = sentence * 200  # about 13,000 characters
    items = "".join(f"<li>Punt nummer {n} van de lijst</li>" for n in range(61))
    page = html(f"<main><article><p>{long_text}</p><ol>{items}</ol></article></main>")
    found = extract.extract(page, "https://www.example.nl/a")
    paragraphs_ = [b["text"] for b in found.blocks if b["type"] == "p"]
    assert len(paragraphs_) == 3 and all(len(p) <= 6000 for p in paragraphs_)
    assert " ".join(paragraphs_) == long_text.strip()
    assert all(p.endswith(".") for p in paragraphs_)
    lists = [b for b in found.blocks if b["type"] == "list"]
    assert [len(b["items"]) for b in lists] == [60, 1]
    assert lists[1]["items"] == ["Punt nummer 60 van de lijst"]
    assert found.words == extract.words_in(long_text) + sum(
        extract.words_in(f"Punt nummer {n} van de lijst") for n in range(61)
    )

    blocks = (
        f'<div class="artikel-tekst"><p>{words(40, "Begin")}.</p></div>'
        '<div class="artikel-tekst"><p>Korte slotzin.</p></div>'
    )
    found = extract.extract(html(f"<main>{blocks}</main>"), "https://www.example.nl/b",
                            selectors=(".artikel-tekst",))
    assert [b["text"] for b in found.blocks if b["type"] == "p"][-1] == "Korte slotzin."

