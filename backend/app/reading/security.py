"""Seal newspaper logins, session cookies, mail passwords and article text for one owner.

AES-GCM with a dedicated key or key material derived for Lezen alone. The associated
data binds every value to its owner and purpose (``reading:<user>:login:<id>:credentials``),
so a sealed value cannot be moved to another owner, login or article. Values are never
logged; errors carry only a short code.
"""

import base64
import json
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy.engine import make_url

from app.core.config import get_settings, is_example


class SealError(Exception):
    def __init__(self, code="configuration"):
        self.code = code
        super().__init__(code)


def key(source=None):
    settings = get_settings()
    dedicated = settings.reading_encryption_key.get_secret_value()
    if source == "reading" or (source is None and dedicated):
        try:
            value = base64.b64decode(dedicated, altchars=b"-_", validate=True)
            if len(value) == 32:
                return "reading", value
        except ValueError:
            pass
        raise SealError()
    materials = {
        "secret": settings.secret_key.get_secret_value(),
        "database": make_url(settings.database_url).password or "",
    }
    for label, material in materials.items():
        # A placeholder from the examples is public: never derive a storage key from it.
        usable = len(material) >= 32 and not is_example(material)
        if (source is None or source == label) and usable:
            derived = HKDF(
                algorithm=SHA256(), length=32, salt=None, info=b"lezen:reading:storage:v1"
            ).derive(material.encode())
            return label, derived
    raise SealError()


def configured():
    try:
        key()
        return True
    except SealError:
        return False


def seal(value, user_id, context):
    source, material = key()
    nonce = secrets.token_bytes(12)
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    encoded = base64.urlsafe_b64encode(
        nonce + AESGCM(material).encrypt(nonce, raw, f"reading:{user_id}:{context}".encode())
    ).decode()
    return f"{source}:{encoded}"


def unseal(value, user_id, context):
    try:
        source, _, encoded = value.partition(":")
        _, material = key(source)
        raw = base64.urlsafe_b64decode(encoded)
        return json.loads(
            AESGCM(material).decrypt(raw[:12], raw[12:], f"reading:{user_id}:{context}".encode())
        )
    except SealError:
        raise
    except Exception:
        raise SealError("unreadable") from None
