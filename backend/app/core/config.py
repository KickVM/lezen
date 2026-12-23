"""Application settings loaded from environment variables."""

import json
import re
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url

# Placeholders from the code, docker-compose.yml and the .env examples ("vervang-door-...").
EXAMPLE_MARKERS = ("vervang-", "change-me", "dev-only")


def normalize_database_url(url: str) -> str:
    value = (url or "").strip()
    if value.startswith("postgres://"):
        return "postgresql+psycopg://" + value[len("postgres://") :]
    if value.startswith("postgresql://"):
        return "postgresql+psycopg://" + value[len("postgresql://") :]
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: str = "development"
    database_url: str = "sqlite:///./lezen.db"
    secret_key: SecretStr = Field(
        default=SecretStr("dev-only-change-me-in-production-32-chars-min")
    )
    reading_encryption_key: SecretStr = Field(default=SecretStr(""))
    allowed_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )
    login_aliases: Annotated[dict[str, str], NoDecode] = Field(default_factory=dict)
    cookie_name: str = "lezen_session"
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    session_days: int = 30
    # Header that a trusted proxy in front of Lezen fills with the visitor's address, such as
    # ``cf-connecting-ip`` behind a Cloudflare tunnel. Empty: the first X-Forwarded-For entry.
    client_ip_header: str = ""
    # Central login via Bonkbox Start (docs/LEZEN.md, *Centrale login*). Off unless the base
    # address, a ticket key (64 hex characters, outside Git) and an explicit user mapping are set.
    sso_start_url: str = ""
    sso_app_id: str = "lezen"
    sso_ticket_key: SecretStr = Field(default=SecretStr(""))
    sso_ticket_key_file: str = ""
    # <name at Start>:<e-mail address or id of the Lezen account>, comma-separated.
    sso_user_map: Annotated[dict[str, str], NoDecode] = Field(default_factory=dict)

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_db_url(cls, value: str) -> str:
        return normalize_database_url(str(value))

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _parse_origins(cls, value: object) -> object:
        if isinstance(value, str):
            value = json.loads(value) if value.lstrip().startswith("[") else value.split(",")
        if isinstance(value, list):
            return [str(part).strip().rstrip("/") for part in value if str(part).strip()]
        return value

    @field_validator("sso_user_map", mode="before")
    @classmethod
    def _parse_sso_user_map(cls, value: object) -> dict[str, str]:
        if value is None or value == "":
            return {}
        if isinstance(value, dict):
            pairs = list(value.items())
        elif isinstance(value, str):
            pairs = [pair.split(":", 1) for pair in value.split(",") if pair.strip()]
        else:
            raise ValueError("Gebruik naam:account voor SSO_USER_MAP")
        mapping = {}
        for pair in pairs:
            if len(pair) != 2 or not all(isinstance(part, str) for part in pair):
                raise ValueError("Gebruik naam:account voor SSO_USER_MAP")
            name, account = pair[0].strip().lower(), pair[1].strip()
            if name and account:
                mapping[name] = account
        return mapping

    @field_validator("login_aliases", mode="before")
    @classmethod
    def _parse_login_aliases(cls, value: object) -> dict[str, str]:
        if value is None:
            return {}
        if isinstance(value, str) and value.lstrip().startswith("{"):
            value = json.loads(value)
        if isinstance(value, dict):
            pairs = value.items()
        elif isinstance(value, str):
            pairs = [
                re.split("[=:]", pair, maxsplit=1) for pair in value.split(",") if pair.strip()
            ]
        else:
            raise ValueError("Gebruik een object of alias=e-mailadres voor LOGIN_ALIASES")

        aliases = {}
        for pair in pairs:
            if len(pair) != 2:
                raise ValueError("Gebruik alias=e-mailadres voor LOGIN_ALIASES")
            alias, email = pair
            if not isinstance(alias, str) or not isinstance(email, str):
                raise ValueError("Aliassen en e-mailadressen moeten tekst zijn")
            alias, email = alias.strip().lower(), email.strip().lower()
            if alias and email:
                aliases[alias] = email
        return aliases


def is_example(value: str) -> bool:
    """True for a placeholder secret from the examples (never a real key)."""
    folded = (value or "").strip().lower()
    return any(marker in folded for marker in EXAMPLE_MARKERS)


def production_problems(settings: Settings) -> list[str]:
    """Why a production setup is unsafe: example secrets or a malformed storage key."""
    if settings.environment != "production":
        return []
    problems = []
    secret = settings.secret_key.get_secret_value()
    if len(secret) < 32 or is_example(secret):
        problems.append("SECRET_KEY is te kort of een voorbeeldwaarde.")
    try:
        password = make_url(settings.database_url).password or ""
    except Exception:  # noqa: BLE001  (an unreadable URL fails later with its own error)
        password = ""
    if is_example(password):
        problems.append("Het databasewachtwoord is een voorbeeldwaarde.")
    dedicated = settings.reading_encryption_key.get_secret_value()
    if dedicated and is_example(dedicated):
        problems.append("READING_ENCRYPTION_KEY is een voorbeeldwaarde.")
    return problems


def checked(settings: Settings) -> Settings:
    """Refuse to start in production with placeholder secrets.

    They would protect sessions and stored logins with a value that is public in the repository.
    """
    problems = production_problems(settings)
    if problems:
        raise RuntimeError("Onveilige productieconfiguratie: " + " ".join(problems))
    return settings


@lru_cache
def get_settings() -> Settings:
    return checked(Settings())
