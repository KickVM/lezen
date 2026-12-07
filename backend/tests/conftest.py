"""Shared test fixtures for Lezen backend tests."""

import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.auth.security import hasher
from app.core.config import get_settings
from app.core.database import Base, SessionLocal, configure_database
from app.core.jobs import JobRun  # noqa: F401
from app.core.rate_limit import limiter
from app.mail.models import MailAccount  # noqa: F401
from app.main import app
from app.reading.models import (  # noqa: F401
    ReadingArticle,
    ReadingLogin,
    ReadingProfile,
    ReadingSource,
)
from app.users.models import AuditLog, User, UserSession  # noqa: F401
from app.widget.models import WidgetToken  # noqa: F401

ORIGIN = {"Origin": "http://localhost:3000"}
OWNER = "test-owner"
OWNER_EMAIL = "eigenaar@voorbeeld.nl"
OWNER_PASSWORD = "test-wachtwoord-eigenaar"
TEST_KEY = base64.urlsafe_b64encode(b"t" * 32).decode()


@pytest.fixture(autouse=True)
def test_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_lezen.db"
    url = f"sqlite:///{db_file.as_posix()}"
    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", url)
    monkeypatch.setattr(settings, "allowed_origins", ["http://localhost:3000"])
    monkeypatch.setattr(settings, "cookie_secure", False)
    monkeypatch.setattr(settings, "reading_encryption_key", SecretStr(TEST_KEY))
    limiter.reset()

    eng = configure_database(url)
    Base.metadata.create_all(bind=eng)
    with SessionLocal() as db:
        db.add(
            User(
                id=OWNER,
                email=OWNER_EMAIL,
                name="Eigenaar",
                password_hash=hasher.hash(OWNER_PASSWORD),
                is_active=True,
            )
        )
        db.commit()
    try:
        yield eng
    finally:
        Base.metadata.drop_all(bind=eng)
        eng.dispose()
        limiter.reset()


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def login(client: TestClient):
    def _login(email: str = OWNER_EMAIL, password: str = OWNER_PASSWORD):
        response = client.post(
            "/api/auth/login",
            json={"email": email, "password": password},
            headers=ORIGIN,
        )
        assert response.status_code == 200, response.text
        return response.json()

    return _login
