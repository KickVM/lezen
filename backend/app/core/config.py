"""Application settings loaded from environment variables."""

import json
import re
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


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


@lru_cache
def get_settings() -> Settings:
    return Settings()
