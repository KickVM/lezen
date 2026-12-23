"""Production refuses placeholder secrets from the examples."""

import base64

import pytest
from pydantic import SecretStr

from app.core.config import Settings, checked, get_settings, production_problems
from app.reading import security

STRONG = base64.urlsafe_b64encode(b"s" * 32).decode()


def settings(**values):
    base = {
        "environment": "production",
        "secret_key": SecretStr(STRONG),
        "reading_encryption_key": SecretStr(STRONG),
        "database_url": f"postgresql+psycopg://lezen:{STRONG}@db:5432/lezen",
    }
    return Settings(**(base | values))


def test_strong_production_settings_pass():
    assert production_problems(settings()) == []
    # Development keeps its convenient defaults.
    assert production_problems(Settings(environment="development")) == []


@pytest.mark.parametrize(
    ("field", "value", "problem"),
    [
        ("secret_key", SecretStr("dev-only-change-me-in-production-32-chars-min"), "SECRET_KEY"),
        ("secret_key", SecretStr("vervang-dit-door-minstens-32-willekeurige-tekens"), "SECRET_KEY"),
        ("secret_key", SecretStr("te-kort"), "SECRET_KEY"),
        (
            "database_url",
            "postgresql+psycopg://lezen:lezen-lokaal-wachtwoord-vervang-in-productie@db/lezen",
            "databasewachtwoord",
        ),
        ("reading_encryption_key", SecretStr("vervang-door-32-bytes-base64"), "READING"),
    ],
)
def test_placeholder_secrets_are_refused_in_production(field, value, problem):
    problems = production_problems(settings(**{field: value}))
    assert len(problems) == 1 and problem in problems[0]


def test_settings_refuse_to_start_with_placeholders():
    with pytest.raises(RuntimeError, match="Onveilige productieconfiguratie"):
        checked(settings(secret_key=SecretStr("dev-only-change-me-in-production-32-chars-min")))
    assert checked(settings()).environment == "production"


def test_storage_key_is_never_derived_from_a_placeholder(monkeypatch):
    current = get_settings()
    monkeypatch.setattr(current, "reading_encryption_key", SecretStr(""))
    monkeypatch.setattr(
        current, "secret_key", SecretStr("dev-only-change-me-in-production-32-chars-min")
    )
    monkeypatch.setattr(current, "database_url", "sqlite:///./lezen.db")
    assert security.configured() is False
    monkeypatch.setattr(current, "secret_key", SecretStr(STRONG))
    assert security.configured() is True
