"""Central login via Bonkbox Start: the test cases of the SSO design, with test keys only.

Tickets are signed here with made-up keys; no real key, user or address is used.
"""

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from app.auth import sso
from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.users.models import User, UserSession

ORIGIN = {"Origin": "http://localhost:3000"}
OWNER_EMAIL = "eigenaar@voorbeeld.nl"
KEY = bytes(range(32))
OTHER_KEY = bytes(32)
START = "https://start.voorbeeld.nl"


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_ticket(state, *, key=KEY, aud="lezen", sub="testgebruiker", iat=None, exp=None, jti=None):
    now = int(time.time())
    iat = now if iat is None else iat
    claims = {
        "iss": START,
        "aud": aud,
        "sub": sub,
        "iat": iat,
        "exp": iat + 60 if exp is None else exp,
        "jti": jti or b64u(f"jti-{time.monotonic_ns()}".encode()),
        "state": state,
    }
    payload = b64u(json.dumps(claims).encode())
    sig = b64u(hmac.new(key, b"bonkbox-sso-ticket-v1." + payload.encode(), hashlib.sha256).digest())
    return f"v1.{payload}.{sig}"


@pytest.fixture(autouse=True)
def sso_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "sso_start_url", START)
    monkeypatch.setattr(settings, "sso_ticket_key", SecretStr(KEY.hex()))
    monkeypatch.setattr(settings, "sso_user_map", {"testgebruiker": OWNER_EMAIL})
    sso.used_tickets.reset()
    sso.health.reset()
    yield settings
    sso.used_tickets.reset()
    sso.health.reset()


def start(client, next_path=None):
    params = {} if next_path is None else {"next": next_path}
    response = client.get("/api/auth/sso/start", params=params, follow_redirects=False)
    assert response.status_code == 302, response.text
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == f"{START}/sso/authorize"
    query = parse_qs(location.query)
    assert query["app"] == ["lezen"]
    assert response.headers["cache-control"] == "private, no-store"
    return query["state"][0]


def callback(client, ticket, state):
    return client.get(
        "/api/auth/sso/callback", params={"ticket": ticket, "state": state}, follow_redirects=False
    )


def sessions() -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count(UserSession.id)))


def test_design_test_vector():
    """The vector from the design: same results as the reference implementation."""
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f")
    ticket = (
        "v1.eyJpc3MiOiJodHRwczovL3N0YXJ0LmJvbmtib3gubmwiLCJhdWQiOiJsZXplbiIsInN1YiI6InRlc3RnZWJy"
        "dWlrZXIiLCJpYXQiOjE3NjcwMDAwMDAsImV4cCI6MTc2NzAwMDA2MCwianRpIjoiZEdWemRIWmxZM1J2Y2kxcWRH"
        "a3RNREUiLCJzdGF0ZSI6ImRHVnpkSE4wWVhSbExUQXhNak0wTlRZM09EayJ9."
        "yKrE3ttRtPWVco9Or8F80qwBbF4NptEmGlPM_iNgFT4"
    )
    state = "dGVzdHN0YXRlLTAxMjM0NTY3ODk"
    assert sso.verify_ticket(ticket, key, "lezen", state, now=1767000030) == "testgebruiker"
    assert sso.verify_ticket(ticket, key, "lezen", state, now=1767000030) is None  # used
    sso.used_tickets.reset()
    assert sso.verify_ticket(ticket, key, "bonk", state, now=1767000030) is None
    assert sso.verify_ticket(ticket, key, "lezen", state, now=1767000061) is None
    assert sso.verify_ticket(ticket, key, "lezen", state + "x", now=1767000030) is None
    assert sso.verify_ticket(ticket, bytes(32), "lezen", state, now=1767000030) is None
    assert sso.verify_ticket(ticket, key, "lezen", state, now=1767000030) == "testgebruiker"


def test_valid_ticket_gives_session_and_returns_to_next(client):
    """Case 1."""
    state = start(client, "/?artikel=voorbeeld-1")
    response = callback(client, make_ticket(state), state)
    assert response.status_code == 303
    assert response.headers["location"] == "/?artikel=voorbeeld-1"
    assert response.headers["cache-control"] == "private, no-store"
    assert client.get("/api/auth/me").json()["email"] == OWNER_EMAIL
    assert sessions() == 1
    assert client.get("/api/auth/sessions").json()["items"][0]["method"] == "start"
    # The state cookie is spent.
    assert "lezen_sso" not in client.cookies


def test_same_ticket_twice_is_refused(client):
    """Case 2."""
    state = start(client)
    ticket = make_ticket(state)
    assert callback(client, ticket, state).status_code == 303
    client.cookies.clear()
    # Even with a fresh state cookie for the same state the jti is spent.
    client.cookies.set("lezen_sso", sso.seal_state(state, "/", int(time.time())))
    again = callback(client, ticket, state)
    assert again.headers["location"] == "/inloggen?sso=mislukt"
    assert sessions() == 1


def test_ticket_without_or_with_foreign_state_cookie_is_refused(client):
    """Case 3: login CSRF."""
    state = start(client)
    client.cookies.clear()
    refused = callback(client, make_ticket(state), state)
    assert refused.headers["location"] == "/inloggen?sso=mislukt"

    second = start(client)
    # A forged or expired cookie does not help either.
    client.cookies.set("lezen_sso", "nep.handtekening")
    assert callback(client, make_ticket(second), second).headers["location"].startswith("/inloggen")
    client.cookies.set("lezen_sso", sso.seal_state(second, "/", int(time.time()) - 400))
    assert callback(client, make_ticket(second), second).headers["location"].startswith("/inloggen")
    assert sessions() == 0


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"key": OTHER_KEY}, "mislukt"),
        ({"aud": "bonk"}, "mislukt"),
        ({"iat": -120}, "mislukt"),  # expired
        ({"iat": -10, "exp": 100}, "mislukt"),  # valid for more than 60 s
        ({"iat": 30}, "mislukt"),  # from the future
        ({"sub": "onbekend"}, "geen-account"),
    ],
)
def test_bad_tickets_are_refused(client, kwargs, reason):
    """Case 4. Times are offsets from now, computed when the test runs."""
    now = int(time.time())
    kwargs = {k: now + v if k in ("iat", "exp") else v for k, v in kwargs.items()}
    state = start(client)
    response = callback(client, make_ticket(state, **kwargs), state)
    assert response.status_code == 303
    assert response.headers["location"] == f"/inloggen?sso={reason}"
    assert sessions() == 0


def test_state_in_ticket_must_match_address(client):
    state = start(client)
    response = callback(client, make_ticket("ander-venster-0123456789"), state)
    assert response.headers["location"] == "/inloggen?sso=mislukt"


def test_mapped_but_inactive_or_missing_account_is_refused(client, sso_settings, monkeypatch):
    monkeypatch.setattr(sso_settings, "sso_user_map", {"testgebruiker": "niemand@voorbeeld.nl"})
    state = start(client)
    assert callback(client, make_ticket(state), state).headers["location"].endswith("geen-account")
    monkeypatch.setattr(sso_settings, "sso_user_map", {"testgebruiker": OWNER_EMAIL})
    with SessionLocal() as db:
        db.scalar(select(User)).is_active = False
        db.commit()
    state = start(client)
    assert callback(client, make_ticket(state), state).headers["location"].endswith("geen-account")
    assert sessions() == 0


@pytest.mark.parametrize(
    "target", ["//evil.example", "/\\evil.example", "https://evil.example", "evil", "/\x07x"]
)
def test_unsafe_next_returns_to_root(client, target):
    """Case 5."""
    state = start(client, target)
    response = callback(client, make_ticket(state), state)
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_start_unreachable_keeps_own_login(client, login, monkeypatch):
    """Case 6: no button when Start does not answer, and the own login keeps working."""

    def down(*_args, **_kwargs):
        raise httpx.ConnectError("onbereikbaar")

    monkeypatch.setattr(sso.httpx, "get", down)
    assert client.get("/api/auth/sso/status").json() == {"available": False}
    login()
    assert client.get("/api/auth/me").status_code == 200


def test_status_checks_health_once_a_minute(client, monkeypatch):
    calls = []

    def healthy(url, **_kwargs):
        calls.append(url)
        return httpx.Response(200, json={"ok": True}, request=httpx.Request("GET", url))

    monkeypatch.setattr(sso.httpx, "get", healthy)
    assert client.get("/api/auth/sso/status").json() == {"available": True}
    assert client.get("/api/auth/sso/status").json() == {"available": True}
    assert calls == [f"{START}/sso/health"]


@pytest.mark.parametrize("missing", ["sso_start_url", "sso_ticket_key", "sso_user_map"])
def test_without_configuration_sso_is_off(client, sso_settings, monkeypatch, missing):
    empty = {"sso_start_url": "", "sso_ticket_key": SecretStr(""), "sso_user_map": {}}[missing]
    monkeypatch.setattr(sso_settings, missing, empty)
    response = client.get("/api/auth/sso/start", follow_redirects=False)
    assert response.headers["location"] == "/inloggen?sso=uit"
    assert client.get("/api/auth/sso/status").json() == {"available": False}
    state = "abcdefghijklmnop0123"
    client.cookies.set("lezen_sso", sso.seal_state(state, "/", int(time.time())))
    assert callback(client, make_ticket(state), state).headers["location"] == "/inloggen?sso=uit"
    assert sessions() == 0


def test_key_from_file(tmp_path, sso_settings, monkeypatch):
    path = tmp_path / "sso-ticket.key"
    path.write_text(KEY.hex() + "\n")
    monkeypatch.setattr(sso_settings, "sso_ticket_key", SecretStr(""))
    monkeypatch.setattr(sso_settings, "sso_ticket_key_file", str(path))
    assert sso.ticket_key() == KEY
    path.write_text("geen-hex")
    assert sso.ticket_key() is None


def test_failed_callbacks_count_against_the_login_limit(client):
    statuses = [
        callback(client, "v1.nep.nep", "abcdefghijklmnop0123").headers["location"]
        for _ in range(21)
    ]
    assert statuses[-1] == "/inloggen?sso=te-vaak&wacht=5"
    assert statuses[0] == "/inloggen?sso=mislukt"


def test_successful_callbacks_do_not_use_up_the_login_limit(client, login):
    """A12: only failed callbacks count; after many successes the own login still works."""
    for _ in range(25):
        state = start(client)
        assert callback(client, make_ticket(state), state).headers["location"] == "/"
    client.cookies.clear()
    login()


def test_two_tabs_can_both_finish_in_either_order(client):
    """A13: the answer to one tab does not spend or wipe the attempt of the other."""
    first = start(client, "/?artikel=voorbeeld-a")
    second = start(client, "/?artikel=voorbeeld-b")
    # A stranger's state is refused and leaves both attempts in place.
    stranger = callback(client, make_ticket("vreemde-state-0123456789"), "vreemde-state-0123456789")
    assert stranger.headers["location"] == "/inloggen?sso=mislukt"
    assert "set-cookie" not in stranger.headers
    done = callback(client, make_ticket(first), first)
    assert done.headers["location"] == "/?artikel=voorbeeld-a"
    again = callback(client, make_ticket(second), second)
    assert again.headers["location"] == "/?artikel=voorbeeld-b"
    # The second login replaced the session of the first in this browser (A18).
    assert sessions() == 1
    assert "lezen_sso" not in client.cookies
    replay = callback(client, make_ticket(first), first)
    assert replay.headers["location"] == "/inloggen?sso=mislukt"


def test_at_most_three_pending_attempts(client):
    states = [start(client) for _ in range(4)]
    assert callback(client, make_ticket(states[0]), states[0]).headers["location"].startswith(
        "/inloggen?sso=mislukt"
    )
    assert callback(client, make_ticket(states[3]), states[3]).headers["location"] == "/"


def test_old_single_attempt_cookie_still_works(client):
    state = "oude-cookie-state-0123456789"
    body = sso.b64u(json.dumps({"s": state, "n": "/", "e": int(time.time()) + 60}).encode())
    client.cookies.set("lezen_sso", f"{body}.{sso._state_mac(body)}")
    assert callback(client, make_ticket(state), state).headers["location"] == "/"


ARTICLE = "0f8fad5b-d9cb-469f-a165-70867728950e"


def test_failed_callback_keeps_the_widget_article(client):
    """A14: after a failed ticket the login page still opens the article afterwards."""
    state = start(client, f"/?artikel={ARTICLE.upper()}")
    expired = make_ticket(state, iat=int(time.time()) - 120)
    location = callback(client, expired, state).headers["location"]
    assert location == f"/inloggen?sso=mislukt&artikel={ARTICLE}"
    # Without a matching attempt nothing from the cookie goes along.
    state = start(client, f"/?artikel={ARTICLE}")
    other = callback(client, make_ticket(state), "andere-state-0123456789ab")
    assert other.headers["location"] == "/inloggen?sso=mislukt"
    # Only a real article id, never another path.
    state = start(client, "/instellingen")
    bad = callback(client, "v1.nep.nep", state).headers["location"]
    assert bad == "/inloggen?sso=mislukt"


@pytest.mark.parametrize("field", ["ticket", "state"])
def test_too_long_fields_return_to_the_form(client, field):
    """A16: no bare 422 that echoes the input, but the usual redirect with no-store."""
    state = start(client)
    params = {"ticket": make_ticket(state), "state": state}
    params[field] = "x" * 5000
    response = client.get("/api/auth/sso/callback", params=params, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/inloggen?sso=mislukt"
    assert response.headers["cache-control"] == "private, no-store"
    assert "x" * 50 not in response.text
    long_next = client.get(
        "/api/auth/sso/start", params={"next": "/" + "y" * 3000}, follow_redirects=False
    )
    assert long_next.status_code == 302


def test_user_map_from_environment():
    settings = Settings(sso_user_map="TestGebruiker:eigenaar@voorbeeld.nl, tweede:abc")
    assert settings.sso_user_map == {
        "testgebruiker": "eigenaar@voorbeeld.nl",
        "tweede": "abc",
    }
