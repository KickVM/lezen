"""Homescreen widget: read-only tokens and the compact Voor jou list.

Only made-up sources and articles; tokens are generated during the test.
"""

import hashlib
from datetime import timedelta
from io import BytesIO

from PIL import Image
from sqlalchemy import select

from app.core.database import SessionLocal, utcnow
from app.core.rate_limit import limiter
from app.reading import net
from app.reading.models import ReadingArticle, ReadingSource
from app.users.models import AuditLog
from app.users.privacy import privacy_export
from app.widget.models import WidgetToken

ORIGIN = {"Origin": "http://localhost:3000"}
OWNER = "test-owner"


def source(db, name, **extra):
    row = ReadingSource(
        user_id=OWNER,
        kind="feed",
        name=name,
        feed_url=f"https://voorbeeld.nl/{name.lower().replace(' ', '-')}/rss",
        identity_hash=f"hash-{name}",
        **extra,
    )
    db.add(row)
    db.commit()
    return row.id


def story(db, source_id, name, key, title, *, hours, **extra):
    url = f"https://voorbeeld.nl/{name.lower().replace(' ', '-')}/{key}"
    row = ReadingArticle(**{
        "user_id": OWNER,
        "source_id": source_id,
        "source_name": name,
        "url": url,
        "url_hash": url,
        "title": title,
        "summary": f"Korte intro bij {title}.",
        "story_key": key,
        "position": 5,
        "published_at": utcnow() - timedelta(hours=hours),
        "topics": [],
        "also": [],
        "version": 1,
    } | extra)
    db.add(row)
    db.commit()
    return row.id


def make_token(client, name="iPhone"):
    response = client.post("/api/widget/tokens", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def widget(client, token, query=""):
    # A fresh client without the session cookie: the token is the only credential.
    client.cookies.clear()
    return client.get(f"/api/widget/voor-jou{query}", headers=bearer(token))


def test_token_is_shown_once_and_only_its_hash_is_stored(client, login):
    login()
    created = make_token(client, "  iPhone   van mij ")
    token = created["token"]
    assert token.startswith("lzw_") and len(token) >= 40
    assert created["item"]["name"] == "iPhone van mij"
    assert created["item"]["last_used_at"] is None
    listed = client.get("/api/widget/tokens").json()
    assert [item["id"] for item in listed["tokens"]] == [created["item"]["id"]]
    assert token not in str(listed) and "hash" not in str(listed)
    with SessionLocal() as db:
        row = db.scalar(select(WidgetToken))
        assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert token not in {row.token_hash, row.name}
        actions = db.scalars(select(AuditLog.action)).all()
        assert "widget.token_created" in actions
        exported = privacy_export(db, OWNER)
    assert exported["widget_tokens"] == [{
        "id": created["item"]["id"],
        "name": "iPhone van mij",
        "created_at": exported["widget_tokens"][0]["created_at"],
        "last_used_at": None,
    }]
    assert token not in str(exported) and row.token_hash not in str(exported)


def test_managing_tokens_needs_session_and_origin(client, login):
    assert client.get("/api/widget/tokens").status_code == 401
    login()
    assert client.post("/api/widget/tokens", json={}).status_code == 403
    token = make_token(client)
    assert client.delete(f"/api/widget/tokens/{token['item']['id']}").status_code == 403
    # A widget token is no session: it cannot manage tokens.
    client.cookies.clear()
    response = client.post("/api/widget/tokens", json={}, headers=ORIGIN | bearer(token["token"]))
    assert response.status_code == 401


def test_at_most_five_tokens(client, login):
    login()
    for _ in range(5):
        make_token(client)
    response = client.post("/api/widget/tokens", json={}, headers=ORIGIN)
    assert response.status_code == 409


def test_token_only_works_for_the_widget_endpoint(client, login):
    login()
    token = make_token(client)["token"]
    client.cookies.clear()
    for path in (
        "/api/auth/me",
        "/api/auth/export",
        "/api/reading/articles?view=foryou",
        "/api/reading/sources",
        "/api/widget/tokens",
    ):
        assert client.get(path, headers=bearer(token)).status_code == 401, path
    response = client.post(
        "/api/reading/refresh", headers=ORIGIN | bearer(token),
    )
    assert response.status_code == 401
    assert widget(client, token).status_code == 200


def test_widget_endpoint_ignores_the_session_cookie_and_bad_tokens(client, login):
    login()
    token = make_token(client)["token"]
    # Logged in, but without a token: refused.
    response = client.get("/api/widget/voor-jou")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    # The token in the address is never accepted (it would end up in access logs).
    client.cookies.clear()
    assert client.get(f"/api/widget/voor-jou?token={token}").status_code == 401
    for value in (f"Basic {token}", "Bearer ", "Bearer lzw_verzonnen", f"Bearer {token}x"):
        response = client.get("/api/widget/voor-jou", headers={"Authorization": value})
        assert response.status_code == 401, value


def test_revoked_token_gets_401_and_is_audited(client, login):
    login()
    created = make_token(client)
    assert widget(client, created["token"]).status_code == 200
    login()
    response = client.delete(f"/api/widget/tokens/{created['item']['id']}", headers=ORIGIN)
    assert response.status_code == 204
    assert client.get("/api/widget/tokens").json()["tokens"] == []
    assert widget(client, created["token"]).status_code == 401
    with SessionLocal() as db:
        assert "widget.token_revoked" in db.scalars(select(AuditLog.action)).all()


def test_password_change_revokes_widget_tokens(client, login):
    login()
    token = make_token(client)["token"]
    response = client.post(
        "/api/auth/password",
        json={"current_password": "test-wachtwoord-eigenaar", "new_password": "nieuw-wachtwoord-1"},
        headers=ORIGIN,
    )
    assert response.status_code == 204, response.text
    assert widget(client, token).status_code == 401


def test_last_used_is_recorded(client, login):
    login()
    created = make_token(client)
    assert widget(client, created["token"]).status_code == 200
    login()
    item = client.get("/api/widget/tokens").json()["tokens"][0]
    assert item["last_used_at"] is not None


def test_widget_follows_voor_jou_order_without_sport_and_with_always_shown(client, login):
    login()
    with SessionLocal() as db:
        north = source(db, "Dagblad Noord")
        south = source(db, "Dagblad Zuid")
        rare = source(db, "Voorbeeldbrief", always_show=True)
        story(db, north, "Dagblad Noord", "kabinet", "Kabinet valt over begroting", hours=1,
              position=0)
        story(db, north, "Dagblad Noord", "haven", "Haven breidt uit", hours=3)
        story(db, south, "Dagblad Zuid", "dijk", "Dijk wordt versterkt", hours=2)
        story(db, south, "Dagblad Zuid", "live", "Liveblog: storm trekt over het land", hours=2,
              url="https://voorbeeld.nl/liveblog/storm", url_hash="live")
        story(db, north, "Dagblad Noord", "voetbal", "Club wint de topper", hours=1,
              section="Sport")
        story(db, rare, "Voorbeeldbrief", "brief", "Nieuwe modellen deze week", hours=72)
        story(db, north, "Dagblad Noord", "gelezen", "Al gelezen", hours=1, read_at=utcnow())
    app_items = client.get("/api/reading/articles?view=foryou").json()["items"]
    token = make_token(client)["token"]
    response = widget(client, token, "?limit=10")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    items = response.json()["items"]
    assert [item["id"] for item in items] == [item["id"] for item in app_items]
    titles = [item["title"] for item in items]
    assert titles[1] == "Nieuwe modellen deze week"
    assert "Club wint de topper" not in titles and "Al gelezen" not in titles
    first = items[0]
    assert set(first) == {
        "id", "title", "source", "published_at", "liveblog", "others", "path", "image_url",
    }
    assert first["path"] == f"/?artikel={first['id']}"
    assert first["source"] == app_items[0]["source_name"]
    assert next(item for item in items if item["title"].startswith("Liveblog"))["liveblog"]
    assert not any(key in str(items) for key in ("summary", "url\""))


def test_widget_limit_defaults_to_five_and_is_capped_at_ten(client, login):
    login()
    with SessionLocal() as db:
        for number in range(4):
            paper = source(db, f"Dagblad {number}")
            for item in range(4):
                story(db, paper, f"Dagblad {number}", f"s{number}-{item}",
                      f"Bericht {number}-{item}", hours=1 + item)
    token = make_token(client)["token"]
    assert len(widget(client, token).json()["items"]) == 5
    assert len(widget(client, token, "?limit=2").json()["items"]) == 2
    assert len(widget(client, token, "?limit=10").json()["items"]) == 10
    assert widget(client, token, "?limit=11").status_code == 422
    assert widget(client, token, "?limit=0").status_code == 422


def test_widget_is_rate_limited(client, login):
    login()
    token = make_token(client)["token"]
    limiter.reset()
    codes = [widget(client, token).status_code for _ in range(31)]
    assert codes[:30] == [200] * 30
    assert codes[30] == 429


def test_tokens_are_per_owner(client, login):
    from app.auth.security import hasher
    from app.users.models import User

    with SessionLocal() as db:
        db.add(User(id="ander", email="ander@voorbeeld.nl", name="Ander",
                    password_hash=hasher.hash("ander-wachtwoord-1"), is_active=True))
        db.commit()
    login("ander@voorbeeld.nl", "ander-wachtwoord-1")
    other = make_token(client)
    login()
    assert client.get("/api/widget/tokens").json()["tokens"] == []
    response = client.delete(f"/api/widget/tokens/{other['item']['id']}", headers=ORIGIN)
    assert response.status_code == 404


def photo(client, article_id, token, query=""):
    return client.get(f"/api/widget/voor-jou/{article_id}/foto{query}", headers=bearer(token))


def png(width=1600, height=900):
    buffer = BytesIO()
    Image.new("RGB", (width, height), (30, 90, 160)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_widget_lists_a_photo_address_only_for_articles_with_a_photo(client, login):
    login()
    with SessionLocal() as db:
        paper = source(db, "Dagblad Foto")
        with_photo = story(db, paper, "Dagblad Foto", "met", "Bericht met foto", hours=1,
                           image_url="https://voorbeeld.nl/media/kop.png")
        story(db, paper, "Dagblad Foto", "zonder", "Bericht zonder foto", hours=2)
    token = make_token(client)["token"]
    items = {i["title"]: i for i in widget(client, token).json()["items"]}
    photo = items["Bericht met foto"]["image_url"]
    assert photo.startswith(f"/api/widget/voor-jou/{with_photo}/foto?v=")
    assert items["Bericht zonder foto"]["image_url"] is None


def test_widget_photo_is_served_with_the_token_only(client, login, monkeypatch):
    login()
    with SessionLocal() as db:
        paper = source(db, "Dagblad Foto")
        article_id = story(db, paper, "Dagblad Foto", "met", "Bericht met foto", hours=1,
                           image_url="https://voorbeeld.nl/media/kop.png")
        no_photo = story(db, paper, "Dagblad Foto", "zonder", "Bericht zonder foto", hours=2)
    calls = []

    def download(url, **options):
        calls.append(url)
        assert options["https_only"]
        return net.Page(url, png(), "image/png", None, None)

    monkeypatch.setattr(net, "download", download)
    token = make_token(client)["token"]
    address = widget(client, token).json()["items"][0]["image_url"]
    assert address.startswith(f"/api/widget/voor-jou/{article_id}/foto")

    client.cookies.clear()
    served = client.get(address, headers=bearer(token))
    assert served.status_code == 200, served.text
    assert served.headers["content-type"] == "image/webp"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert calls == ["https://voorbeeld.nl/media/kop.png"]
    with Image.open(BytesIO(served.content)) as pic:
        assert pic.width == 1200

    # Without a token (also with a valid session cookie) there is no photo.
    assert client.get(address).status_code == 401
    assert client.get(address, headers=bearer("lzw_onzin")).status_code == 401
    login()
    assert client.get(address).status_code == 401
    # A replaced photo, an unknown article and an article without a photo are all 404.
    client.cookies.clear()
    assert photo(client, article_id, token, "?v=oud").status_code == 404
    assert photo(client, article_id, token).status_code == 200
    missing = "00000000-0000-4000-8000-000000000000"
    assert photo(client, missing, token).status_code == 404
    assert photo(client, no_photo, token).status_code == 404


def test_widget_photo_stays_inside_the_owner_and_the_token(client, login, monkeypatch):
    from app.auth.security import hasher
    from app.users.models import User

    login()
    with SessionLocal() as db:
        paper = source(db, "Dagblad Foto")
        article_id = story(db, paper, "Dagblad Foto", "met", "Bericht met foto", hours=1,
                           image_url="https://voorbeeld.nl/media/kop.png")
        db.add(User(id="ander", email="ander@voorbeeld.nl", name="Ander",
                    password_hash=hasher.hash("ander-wachtwoord-1"), is_active=True))
        db.commit()
    monkeypatch.setattr(
        net, "download", lambda url, **options: net.Page(url, png(), "image/png", None, None)
    )
    login("ander@voorbeeld.nl", "ander-wachtwoord-1")
    other = make_token(client)["token"]
    client.cookies.clear()
    assert photo(client, article_id, other).status_code == 404

    login()
    token = make_token(client)["token"]
    client.cookies.clear()
    # The token still does not open the session-only image proxy.
    proxy = f"/api/reading/articles/{article_id}/images/cover"
    assert client.get(proxy, headers=bearer(token)).status_code == 401
    ok = photo(client, article_id, token)
    assert ok.status_code == 200

    # A revoked token loses the photo too.
    login()
    token_id = client.get("/api/widget/tokens").json()["tokens"][0]["id"]
    assert client.delete(f"/api/widget/tokens/{token_id}", headers=ORIGIN).status_code == 204
    client.cookies.clear()
    assert photo(client, article_id, token).status_code == 401


def test_widget_photo_failure_is_a_plain_404(client, login, monkeypatch):
    login()
    with SessionLocal() as db:
        paper = source(db, "Dagblad Foto")
        article_id = story(db, paper, "Dagblad Foto", "kapot", "Bericht met kapotte foto", hours=1,
                           image_url="https://voorbeeld.nl/media/kapot.png")
    monkeypatch.setattr(
        net, "download", lambda url, **o: net.Page(url, b"geen plaatje", "image/png", None, None)
    )
    token = make_token(client)["token"]
    client.cookies.clear()
    response = photo(client, article_id, token)
    assert response.status_code == 404
