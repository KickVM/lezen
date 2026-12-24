"""Authentication, Origin enforcement, rate limiting, privacy export and CLI tests."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app import cli
from app.auth.security import hasher
from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.main import app
from app.users.models import AuditLog, User, UserSession
from app.widget.models import WidgetToken

ORIGIN = {"Origin": "http://localhost:3000"}


def test_health_and_no_public_registration(client):
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.post("/api/auth/register", json={}, headers=ORIGIN).status_code == 404
    assert client.get("/api/auth/me").status_code == 401


def test_personal_api_answers_are_not_cached(client, login):
    login()
    for path in ("/api/auth/me", "/api/auth/export", "/api/reading/sources"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-frame-options"] == "DENY"
    assert client.get("/api/auth/me", cookies={}).headers["cache-control"] == "private, no-store"


def test_login_origin_check_and_logout(client, login):
    # Missing or untrusted Origin is refused.
    no_origin = client.post(
        "/api/auth/login",
        json={"email": "eigenaar@voorbeeld.nl", "password": "test-wachtwoord-eigenaar"},
    )
    assert no_origin.status_code == 403
    bad_origin = client.post(
        "/api/auth/login",
        json={"email": "eigenaar@voorbeeld.nl", "password": "test-wachtwoord-eigenaar"},
        headers={"Origin": "https://kwaad.example.com"},
    )
    assert bad_origin.status_code == 403

    # Wrong password returns 401.
    wrong = client.post(
        "/api/auth/login",
        json={"email": "eigenaar@voorbeeld.nl", "password": "verkeerd-wachtwoord"},
        headers=ORIGIN,
    )
    assert wrong.status_code == 401

    # Valid login sets HttpOnly cookie and unlocks /me.
    user = login()
    assert user["email"] == "eigenaar@voorbeeld.nl"
    cookie_name = get_settings().cookie_name
    assert cookie_name in client.cookies
    me = client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["id"] == user["id"]

    # Logout clears session.
    out = client.post("/api/auth/logout", headers=ORIGIN)
    assert out.status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_login_ignores_email_case_and_spaces(login):
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "eigenaar@voorbeeld.nl"))
        user.email = "Eigenaar@Voorbeeld.NL"
        db.commit()

    assert login(email="  EIGENAAR@voorbeeld.nl  ")["email"] == "Eigenaar@Voorbeeld.NL"


@pytest.fixture
def aliases(monkeypatch):
    monkeypatch.setattr(get_settings(), "login_aliases", {"lezer": "eigenaar@voorbeeld.nl"})


@pytest.mark.parametrize("identifier", ["lezer", "LEZER", " LeZeR "])
def test_login_with_alias(login, aliases, identifier):
    assert login(email=identifier)["email"] == "eigenaar@voorbeeld.nl"


@pytest.mark.parametrize("identifier", ["onbekend", "   "])
def test_login_rejects_unknown_or_blank_identifier(client, aliases, identifier):
    response = client.post(
        "/api/auth/login",
        json={"email": identifier, "password": "test-wachtwoord-eigenaar"},
        headers=ORIGIN,
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "E-mailadres, gebruikersnaam of wachtwoord klopt niet."


def test_login_alias_shares_email_rate_limit(client, aliases):
    for identifier in [" LeZeR ", "Eigenaar@Voorbeeld.nl"] * 5:
        response = client.post(
            "/api/auth/login",
            json={"email": identifier, "password": "verkeerd-wachtwoord"},
            headers=ORIGIN,
        )
        assert response.status_code == 401

    response = client.post(
        "/api/auth/login",
        json={"email": "eigenaar@voorbeeld.nl", "password": "test-wachtwoord-eigenaar"},
        headers=ORIGIN,
    )
    assert response.status_code == 429


@pytest.mark.parametrize(
    ("configured_aliases", "expected"),
    [
        (None, {}),
        ("", {}),
        ("  ", {}),
        ("  LeZeR = LEZER@Voorbeeld.NL  ", {"lezer": "lezer@voorbeeld.nl"}),
        (
            "lezer:lezer@voorbeeld.nl, Redactie=redactie@voorbeeld.nl, , leeg=, =leeg@voorbeeld.nl",
            {"lezer": "lezer@voorbeeld.nl", "redactie": "redactie@voorbeeld.nl"},
        ),
        (' {" LeZeR ": " Lezer@Voorbeeld.NL ", "leeg": ""} ', {"lezer": "lezer@voorbeeld.nl"}),
    ],
)
def test_login_aliases_from_environment(monkeypatch, configured_aliases, expected):
    if configured_aliases is None:
        monkeypatch.delenv("LOGIN_ALIASES", raising=False)
    else:
        monkeypatch.setenv("LOGIN_ALIASES", configured_aliases)
    assert Settings(_env_file=None).login_aliases == expected


def test_login_aliases_from_direct_settings():
    assert Settings(login_aliases=None, _env_file=None).login_aliases == {}
    settings = Settings(
        login_aliases={" LeZeR ": " LeZeR@Voorbeeld.NL ", " ": "leeg@voorbeeld.nl"},
        _env_file=None,
    )
    assert settings.login_aliases == {"lezer": "lezer@voorbeeld.nl"}


@pytest.mark.parametrize(
    "configured_origins",
    [
        "https://lezen.voorbeeld.ts.net",
        "https://lezen.voorbeeld.ts.net/, https://lezen-alt.voorbeeld.ts.net",
        '["https://lezen.voorbeeld.ts.net/"]',
    ],
)
def test_production_origin_and_secure_cookie(monkeypatch, configured_origins):
    origin = "https://lezen.voorbeeld.ts.net"
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ALLOWED_ORIGINS", configured_origins)
    monkeypatch.setenv("COOKIE_SECURE", "true")
    production = Settings(_env_file=None)
    assert production.environment == "production"
    assert production.allowed_origins[0] == origin
    assert production.cookie_secure is True
    monkeypatch.setattr(get_settings(), "allowed_origins", production.allowed_origins)
    monkeypatch.setattr(get_settings(), "cookie_secure", production.cookie_secure)

    credentials = {"email": "eigenaar@voorbeeld.nl", "password": "test-wachtwoord-eigenaar"}
    with TestClient(app, base_url=origin) as client:
        rejected = client.post(
            "/api/auth/login", json=credentials, headers={"Origin": "http://frontend:3000"}
        )
        assert rejected.status_code == 403
        response = client.post("/api/auth/login", json=credentials, headers={"Origin": origin})
        assert response.status_code == 200
        cookie = response.headers["set-cookie"]
        assert "Secure" in cookie and "HttpOnly" in cookie
        assert client.get("/api/auth/me").status_code == 200


def test_password_change_and_rate_limit(client, login):
    login()
    bad = client.post(
        "/api/auth/password",
        json={"current_password": "fout", "new_password": "nieuw-lang-wachtwoord-123"},
        headers=ORIGIN,
    )
    assert bad.status_code == 400
    short = client.post(
        "/api/auth/password",
        json={"current_password": "test-wachtwoord-eigenaar", "new_password": "kort"},
        headers=ORIGIN,
    )
    assert short.status_code == 422

    changed = client.post(
        "/api/auth/password",
        json={
            "current_password": "test-wachtwoord-eigenaar",
            "new_password": "nieuw-lang-wachtwoord-123",
        },
        headers=ORIGIN,
    )
    assert changed.status_code == 204
    # Still authenticated on the new session cookie.
    assert client.get("/api/auth/me").status_code == 200
    client.post("/api/auth/logout", headers=ORIGIN)
    client.cookies.clear()
    login(password="nieuw-lang-wachtwoord-123")

    # Export endpoint returns structured data without password hashes.
    exported = client.get("/api/auth/export")
    assert exported.status_code == 200
    body = exported.json()
    assert "password_hash" not in json.dumps(body)
    assert body["user"]["email"] == "eigenaar@voorbeeld.nl"

    # Login rate limit triggers after repeated attempts.
    client.post("/api/auth/logout", headers=ORIGIN)
    client.cookies.clear()
    statuses = []
    for _ in range(12):
        resp = client.post(
            "/api/auth/login",
            json={"email": "rate@voorbeeld.nl", "password": "fout-wachtwoord-123"},
            headers=ORIGIN,
        )
        statuses.append(resp.status_code)
    assert 429 in statuses


def test_cli_user_management_and_run_jobs(capsys):
    assert (
        cli.main(
            [
                "create-user",
                "--email",
                "nieuw@voorbeeld.nl",
                "--password",
                "veilig-wachtwoord-123",
                "--name",
                "Nieuwe Lezer",
            ]
        )
        == 0
    )
    created = json.loads(capsys.readouterr().out)
    assert created["email"] == "nieuw@voorbeeld.nl"

    assert cli.main(["list-users"]) == 0
    users = json.loads(capsys.readouterr().out)
    assert any(u["email"] == "nieuw@voorbeeld.nl" for u in users)

    assert (
        cli.main(
            [
                "reset-password",
                "--email",
                "nieuw@voorbeeld.nl",
                "--password",
                "ander-veilig-wachtwoord",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert cli.main(["run-jobs", "--no-bodies"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["sources"] == 0 and summary["articles"] == 0

    assert cli.main(["delete-user", "--email", "nieuw@voorbeeld.nl"]) == 0
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.email == "nieuw@voorbeeld.nl")) is None


def _reset_elsewhere(password: str = "elders-gewijzigd-wachtwoord") -> None:
    """Commit a password reset from another connection, as the CLI or a second device would."""
    with SessionLocal() as other:
        user = other.get(User, "test-owner")
        user.password_hash = hasher.hash(password)
        other.execute(delete(UserSession).where(UserSession.user_id == user.id))
        other.commit()


def test_login_refused_when_password_changes_during_check(client, monkeypatch):
    """A02: a reset that commits while the old password is verified must win."""
    from app.auth import router as auth_router

    real_verify = auth_router.verify_password

    def slow_verify(password_hash, password):
        ok = real_verify(password_hash, password)
        _reset_elsewhere()
        return ok

    monkeypatch.setattr(auth_router, "verify_password", slow_verify)
    response = client.post(
        "/api/auth/login",
        json={"email": "eigenaar@voorbeeld.nl", "password": "test-wachtwoord-eigenaar"},
        headers=ORIGIN,
    )
    assert response.status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(func.count(UserSession.id))) == 0


def test_session_ended_by_reset_cannot_change_password_or_make_widget_code(
    client, login, monkeypatch
):
    """A02: a request that authenticated just before a reset may not write afterwards."""
    from app.auth import security

    login()
    real_lock = security.lock_user

    def lock_after_reset(db, user_id):
        _reset_elsewhere()
        return real_lock(db, user_id)

    monkeypatch.setattr(security, "lock_user", lock_after_reset)
    made = client.post("/api/widget/tokens", json={"name": "iPhone"}, headers=ORIGIN)
    assert made.status_code == 401
    changed = client.post(
        "/api/auth/password",
        json={
            "current_password": "test-wachtwoord-eigenaar",
            "new_password": "nieuw-lang-wachtwoord-123",
        },
        headers=ORIGIN,
    )
    assert changed.status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(func.count(WidgetToken.id))) == 0
        user = db.get(User, "test-owner")
        assert hasher.verify(user.password_hash, "elders-gewijzigd-wachtwoord")


def test_login_still_works_without_concurrent_change(login):
    login()
    with SessionLocal() as db:
        assert db.scalar(select(func.count(UserSession.id))) == 1


def _login_attempt(client, email="meting@voorbeeld.nl", **headers):
    return client.post(
        "/api/auth/login",
        json={"email": email, "password": "fout-wachtwoord-123"},
        headers={**ORIGIN, **headers},
    ).status_code


def test_trusted_client_ip_header_ignores_spoofed_forwarded_for(client, monkeypatch):
    """A03: behind Cloudflare only CF-Connecting-IP counts, not a visitor's X-Forwarded-For."""
    monkeypatch.setattr(get_settings(), "client_ip_header", "CF-Connecting-IP")
    statuses = [
        _login_attempt(
            client, **{"X-Forwarded-For": f"198.51.100.{i}", "CF-Connecting-IP": "203.0.113.7"}
        )
        for i in range(12)
    ]
    assert statuses[:10] == [401] * 10 and statuses[10:] == [429, 429]
    # Another real visitor is not affected; an unusable header value falls back to the peer.
    assert _login_attempt(client, **{"CF-Connecting-IP": "203.0.113.8"}) == 401
    other = _login_attempt(client, email="ander@voorbeeld.nl", **{"CF-Connecting-IP": "geen-ip"})
    assert other == 401


def test_account_limit_holds_across_addresses(client, monkeypatch):
    """A03: rotating addresses does not give unlimited guesses for one account."""
    from app.core import rate_limit

    monkeypatch.setattr(rate_limit, "LOGIN_PER_ACCOUNT", (5, 3600))
    statuses = [
        _login_attempt(client, **{"X-Forwarded-For": f"198.51.100.{i}"}) for i in range(6)
    ]
    assert statuses == [401] * 5 + [429]
    # A different account from the same addresses still gets its own attempts.
    spoofed = {"X-Forwarded-For": "198.51.100.1"}
    other = _login_attempt(client, email="ander@voorbeeld.nl", **spoofed)
    assert other == 401


def test_limiter_forgets_expired_buckets(monkeypatch):
    """A04: old one-off addresses do not stay in memory until a restart."""
    from app.core import rate_limit

    clock = [1000.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: clock[0])
    limiter = rate_limit.RateLimiter()
    for i in range(50):
        limiter.hit(f"login:ip:198.51.100.{i}", limit=20, window_seconds=300)
    limiter.hit("mut:203.0.113.1", limit=240, window_seconds=60)
    assert len(limiter) == 51
    clock[0] += 120  # the 60-second bucket has expired, the 300-second ones not yet
    limiter.hit("mut:203.0.113.2", limit=240, window_seconds=60)
    assert len(limiter) == 51
    clock[0] += 400
    limiter.hit("mut:203.0.113.3", limit=240, window_seconds=60)
    assert len(limiter) == 1


def test_unknown_account_costs_one_password_check(client, monkeypatch):
    """A05: an unknown or inactive account is checked against a dummy hash, like a wrong one."""
    from app.auth import router as auth_router

    calls = []
    real_verify = auth_router.verify_password

    def counting(password_hash, password):
        calls.append(password_hash)
        return real_verify(password_hash, password)

    monkeypatch.setattr(auth_router, "verify_password", counting)
    assert _login_attempt(client, email="bestaat-niet@voorbeeld.nl") == 401
    assert calls == [auth_router.DUMMY_HASH]


def test_expired_sessions_and_old_job_runs_are_pruned():
    from datetime import timedelta

    from app.auth.security import create_session, prune_sessions
    from app.core.database import utcnow
    from app.core.jobs import JobRun, prune_runs

    with SessionLocal() as db:
        user = db.get(User, "test-owner")
        create_session(db, user)
        create_session(db, user)
        db.flush()
        old = db.scalars(select(UserSession)).first()
        old.expires_at = utcnow() - timedelta(minutes=1)
        db.add(JobRun(job_name="oud", trigger="cli", started_at=utcnow() - timedelta(days=31)))
        db.add(JobRun(job_name="nieuw", trigger="cli", started_at=utcnow() - timedelta(days=1)))
        db.commit()
        assert prune_sessions(db) == 1
        assert db.scalar(select(func.count()).select_from(UserSession)) == 1
        assert prune_runs(db) == 1
        assert db.scalars(select(JobRun.job_name)).all() == ["nieuw"]


def test_last_seen_is_written_at_most_once_an_hour(client, login):
    from datetime import timedelta

    from app.core.database import aware, utcnow

    login()
    with SessionLocal() as db:
        first = db.scalar(select(UserSession)).last_seen_at
    assert client.get("/api/auth/me").status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(UserSession)).last_seen_at == first
        db.scalar(select(UserSession)).last_seen_at = utcnow() - timedelta(hours=2)
        db.commit()
    assert client.get("/api/auth/me").status_code == 200
    with SessionLocal() as db:
        seen = db.scalar(select(UserSession)).last_seen_at
        assert utcnow() - aware(seen) < timedelta(minutes=1)


def test_cli_reads_password_from_stdin_or_prompt_and_checks_input(capsys, monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("wachtwoord-via-stdin\n"))
    assert cli.main(["create-user", "--email", " Stdin@Voorbeeld.nl ", "--password-stdin"]) == 0
    assert json.loads(capsys.readouterr().out)["email"] == "stdin@voorbeeld.nl"
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "stdin@voorbeeld.nl"))
        assert hasher.verify(user.password_hash, "wachtwoord-via-stdin")

    typed = iter(["getypt-wachtwoord-1", "getypt-wachtwoord-1"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(typed))
    assert cli.main(["reset-password", "--email", "stdin@voorbeeld.nl"]) == 0
    capsys.readouterr()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "stdin@voorbeeld.nl"))
        assert hasher.verify(user.password_hash, "getypt-wachtwoord-1")

    different = iter(["getypt-wachtwoord-1", "ander-wachtwoord-2"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(different))
    assert cli.main(["reset-password", "--email", "stdin@voorbeeld.nl"]) == 1
    assert "niet gelijk" in capsys.readouterr().err

    monkeypatch.setattr("sys.stdin", io.StringIO("x" * 501 + "\n"))
    assert cli.main(["reset-password", "--email", "stdin@voorbeeld.nl", "--password-stdin"]) == 1
    assert "hooguit 500" in capsys.readouterr().err
    for email in ("", "   ", "geen-adres", "@voorbeeld.nl", "a" * 250 + "@v.nl"):
        assert cli.main(["create-user", "--email", email, "--password", "lang-genoeg-123"]) == 1
    assert cli.main([
        "create-user", "--email", "naam@voorbeeld.nl", "--password", "lang-genoeg-123",
        "--name", "n" * 121,
    ]) == 1
    capsys.readouterr()


OWNER_EMAIL_FOR_DEVICES = "eigenaar@voorbeeld.nl"
OWNER_PASSWORD_FOR_DEVICES = "test-wachtwoord-eigenaar"
IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.2 Mobile/15E148 Safari/604.1"
)
MAC_CHROME = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@pytest.mark.parametrize(
    ("agent", "label"),
    [
        (IPHONE, "Safari op iPhone"),
        (MAC_CHROME, "Chrome op Mac"),
        ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
         "Firefox op Windows"),
        ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
         "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0", "Edge op Windows"),
        ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 "
         "(KHTML, like Gecko) Mobile/15E148", "iPhone"),
        ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
         "Chrome/131.0.0.0 Mobile Safari/537.36", "Chrome op Android"),
        ("testclient", None),
        ("", None),
        (None, None),
    ],
)
def test_device_label_is_coarse(agent, label):
    from app.auth.security import device_label

    assert device_label(agent) == label


def test_logged_in_devices_can_be_listed_and_logged_out(client, login):
    phone = TestClient(app)
    response = phone.post(
        "/api/auth/login",
        json={"email": OWNER_EMAIL_FOR_DEVICES, "password": OWNER_PASSWORD_FOR_DEVICES},
        headers={**ORIGIN, "User-Agent": IPHONE},
    )
    assert response.status_code == 200
    client.headers["User-Agent"] = MAC_CHROME
    login()
    third = TestClient(app)
    third.post(
        "/api/auth/login",
        json={"email": OWNER_EMAIL_FOR_DEVICES, "password": OWNER_PASSWORD_FOR_DEVICES},
        headers=ORIGIN,
    )

    items = client.get("/api/auth/sessions").json()["items"]
    assert len(items) == 3
    assert items[0]["current"] is True and items[0]["device"] == "Chrome op Mac"
    assert items[0]["method"] == "password"
    assert {item["device"] for item in items[1:]} == {"Safari op iPhone", None}
    assert all("token" not in key for item in items for key in item)

    # This device is ended with Uitloggen, not here.
    assert client.delete(f"/api/auth/sessions/{items[0]['id']}", headers=ORIGIN).status_code == 400
    iphone = next(item for item in items if item["device"] == "Safari op iPhone")
    assert client.delete(f"/api/auth/sessions/{iphone['id']}").status_code == 403  # no Origin
    assert client.delete(f"/api/auth/sessions/{iphone['id']}", headers=ORIGIN).status_code == 204
    assert phone.get("/api/auth/me").status_code == 401
    assert client.delete(f"/api/auth/sessions/{iphone['id']}", headers=ORIGIN).status_code == 404

    assert client.post("/api/auth/sessions/end-others", headers=ORIGIN).json() == {"ended": 1}
    assert third.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me").status_code == 200
    assert [item["current"] for item in client.get("/api/auth/sessions").json()["items"]] == [True]
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditLog.action)))
    assert {"auth.session_ended", "auth.other_sessions_ended"} <= actions

    export = client.get("/api/auth/export").json()["sessions"]
    assert [row["device"] for row in export] == ["Chrome op Mac"]
    assert "token_hash" not in export[0]


def test_other_owner_cannot_end_my_session(client, login):
    from app.auth.security import create_session

    with SessionLocal() as db:
        other = User(email="ander@voorbeeld.nl", name="Ander", password_hash=hasher.hash("x" * 12))
        db.add(other)
        db.flush()
        create_session(db, other)
        db.commit()
        foreign = db.scalar(select(UserSession).where(UserSession.user_id == other.id)).id
    login()
    assert client.delete(f"/api/auth/sessions/{foreign}", headers=ORIGIN).status_code == 404
    assert len(client.get("/api/auth/sessions").json()["items"]) == 1


def test_second_login_in_the_same_browser_replaces_the_session(client, login):
    """A18: logging in again does not leave the old session behind as a seemingly other device."""
    login()
    login()
    assert len(client.get("/api/auth/sessions").json()["items"]) == 1
    other = TestClient(app)
    response = other.post(
        "/api/auth/login",
        json={"email": OWNER_EMAIL_FOR_DEVICES, "password": OWNER_PASSWORD_FOR_DEVICES},
        headers=ORIGIN,
    )
    assert response.status_code == 200
    login()
    assert len(client.get("/api/auth/sessions").json()["items"]) == 2
    assert client.post("/api/auth/logout", headers=ORIGIN).status_code == 204
    assert other.get("/api/auth/me").status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(func.count(UserSession.id))) == 1


@pytest.mark.parametrize("action", ["end-others", "end-one"])
def test_ending_sessions_after_a_password_change_elsewhere_keeps_the_new_session(
    client, login, monkeypatch, action
):
    """A19: a password change on another device between the session check and the delete wins."""
    from app.auth import router as auth_router
    from app.auth.security import create_session

    login()
    with SessionLocal() as db:
        create_session(db, db.get(User, "test-owner"))
        db.commit()
        target = db.scalar(select(UserSession.id).order_by(UserSession.created_at.desc()))
    real = auth_router.lock_session_user

    def change_password_first(request, db, user):
        # What a password change on device B commits: all sessions gone, one new session.
        with SessionLocal() as other:
            other.execute(delete(UserSession).where(UserSession.user_id == user.id))
            create_session(other, other.get(User, user.id))
            other.commit()
        return real(request, db, user)

    monkeypatch.setattr(auth_router, "lock_session_user", change_password_first)
    if action == "end-others":
        response = client.post("/api/auth/sessions/end-others", headers=ORIGIN)
    else:
        response = client.delete(f"/api/auth/sessions/{target}", headers=ORIGIN)
    assert response.status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(func.count(UserSession.id))) == 1


def test_too_many_logins_say_how_long_to_wait(client):
    for _ in range(10):
        client.post(
            "/api/auth/login",
            json={"email": OWNER_EMAIL_FOR_DEVICES, "password": "fout-wachtwoord-123"},
            headers=ORIGIN,
        )
    response = client.post(
        "/api/auth/login",
        json={"email": OWNER_EMAIL_FOR_DEVICES, "password": "fout-wachtwoord-123"},
        headers=ORIGIN,
    )
    assert response.status_code == 429
    assert response.json()["detail"].endswith("Probeer het over 5 minuten opnieuw.")
    assert 290 <= int(response.headers["retry-after"]) <= 300
