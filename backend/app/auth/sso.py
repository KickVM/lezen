"""Central login via Bonkbox Start (one-time tickets per app, HMAC-SHA256).

Flow: ``GET /auth/sso/start?next=/pad`` sets a short signed state cookie and sends the browser to
Start. Start sends it back to the fixed callback ``/auth/sso/callback?ticket=…&state=…``. The
ticket is accepted only with a valid signature for this app's key, the own ``aud``, the state of
the address *and* of the state cookie, a short lifetime, an unused ``jti`` and a ``sub`` that the
configuration explicitly maps to an active Lezen account. Then Lezen makes its own session, just
like a password login. The own login stays as a fallback; widget tokens are not involved.

The browser reaches these routes through the frontend rewrite ``/auth/sso/*`` →
``/api/auth/sso/*`` (frontend/next.config.ts).
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.security import create_session, lock_user, set_session_cookie
from app.core.config import get_settings
from app.core.database import get_db
from app.core.http import audit
from app.core.rate_limit import client_ip, limiter
from app.users.models import User

logger = logging.getLogger("lezen")
router = APIRouter(prefix="/auth/sso", tags=["auth"])

TICKET_CONTEXT = b"bonkbox-sso-ticket-v1."
TICKET_MAX = 2048
TICKET_LIFETIME = 60
CLOCK_SKEW = 5
STATE_SECONDS = 300
STATE_PATTERN = re.compile(r"[A-Za-z0-9_-]{16,128}")
HEALTH_SECONDS = 60
HEALTH_TIMEOUT = 2.0
NO_STORE = {"Cache-Control": "private, no-store"}
# Failed callbacks count against the same per-address limit as wrong passwords.
FAILED_CALLBACKS = (20, 300)


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64u_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def ticket_key() -> bytes | None:
    """The 32-byte key for this app (environment or file); None when missing or malformed."""
    settings = get_settings()
    raw = settings.sso_ticket_key.get_secret_value().strip()
    if not raw and settings.sso_ticket_key_file:
        try:
            raw = Path(settings.sso_ticket_key_file).read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            return None
    try:
        key = bytes.fromhex(raw)
    except ValueError:
        return None
    return key if len(key) == 32 else None


def configured() -> bool:
    settings = get_settings()
    return bool(
        settings.sso_start_url.startswith("https://") or settings.sso_start_url.startswith("http://")
    ) and bool(settings.sso_user_map) and ticket_key() is not None


class UsedTickets:
    """jti -> exp of accepted tickets, kept in memory until they expire."""

    def __init__(self) -> None:
        self._used: dict[str, int] = {}
        self._lock = Lock()

    def claim(self, jti: str, exp: int, now: int) -> bool:
        with self._lock:
            for key in [key for key, until in self._used.items() if until < now]:
                del self._used[key]
            if jti in self._used:
                return False
            self._used[jti] = exp
            return True

    def reset(self) -> None:
        with self._lock:
            self._used.clear()


used_tickets = UsedTickets()


def verify_ticket(ticket: str, key: bytes, app: str, state: str, now: int | None = None):
    """The ``sub`` of a valid ticket, otherwise None. Marks the ``jti`` as used."""
    now = int(time.time()) if now is None else now
    parts = ticket.split(".")
    if len(ticket) > TICKET_MAX or len(parts) != 3 or parts[0] != "v1":
        return None
    expected = b64u(hmac.new(key, TICKET_CONTEXT + parts[1].encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(expected.encode(), parts[2].encode()):
        return None
    try:
        claims = json.loads(b64u_decode(parts[1]))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(claims, dict) or claims.get("aud") != app:
        return None
    if not isinstance(claims.get("state"), str) or not hmac.compare_digest(
        claims["state"].encode(), state.encode()
    ):
        return None
    iat, exp, jti, sub = claims.get("iat"), claims.get("exp"), claims.get("jti"), claims.get("sub")
    if not all(isinstance(value, int) and not isinstance(value, bool) for value in (iat, exp)):
        return None
    if not isinstance(jti, str) or len(jti) < 16 or not isinstance(sub, str) or not sub:
        return None
    if exp < now or iat > now + CLOCK_SKEW or exp - iat > TICKET_LIFETIME:
        return None
    if not used_tickets.claim(jti, exp, now):
        return None
    return sub


def safe_next(value: str | None) -> str:
    """An internal path to return to; anything else becomes ``/``."""
    if not value or len(value) > 512 or not value.startswith("/"):
        return "/"
    if value.startswith("//") or value.startswith("/\\"):
        return "/"
    if any(ord(char) < 32 or char == "\\" for char in value):
        return "/"
    return value


def state_cookie_name() -> str:
    # The __Host- prefix needs Secure; local development runs on plain http.
    return "__Host-lezen-sso" if get_settings().cookie_secure else "lezen_sso"


def _state_mac(body: str) -> str:
    secret = get_settings().secret_key.get_secret_value().encode()
    key = hmac.new(secret, b"lezen-sso-state-v1", hashlib.sha256).digest()
    return b64u(hmac.new(key, body.encode(), hashlib.sha256).digest())


def seal_state(state: str, next_path: str, now: int) -> str:
    body = b64u(json.dumps({"s": state, "n": next_path, "e": now + STATE_SECONDS}).encode())
    return f"{body}.{_state_mac(body)}"


def open_state(value: str | None, now: int) -> dict | None:
    if not value or "." not in value or len(value) > 2048:
        return None
    body, mac = value.rsplit(".", 1)
    if not hmac.compare_digest(_state_mac(body).encode(), mac.encode()):
        return None
    try:
        data = json.loads(b64u_decode(body))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("e"), int) or data["e"] < now:
        return None
    if not isinstance(data.get("s"), str) or not isinstance(data.get("n"), str):
        return None
    return data


def _set_state_cookie(response, value: str, max_age: int) -> None:
    settings = get_settings()
    response.set_cookie(
        key=state_cookie_name(),
        value=value,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def _clear_state_cookie(response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=state_cookie_name(),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


class _Health:
    def __init__(self) -> None:
        self.checked = 0.0
        self.ok = False
        self.lock = Lock()

    def reset(self) -> None:
        with self.lock:
            self.checked, self.ok = 0.0, False


health = _Health()


def start_reachable() -> bool:
    """``/sso/health`` of Start, with a short time-out, cached for a minute."""
    if not configured():
        return False
    now = time.monotonic()
    with health.lock:
        if health.checked and now - health.checked < HEALTH_SECONDS:
            return health.ok
    url = get_settings().sso_start_url.rstrip("/") + "/sso/health"
    try:
        response = httpx.get(url, timeout=HEALTH_TIMEOUT, follow_redirects=False)
        ok = response.status_code == 200 and response.json().get("ok") is True
    except (httpx.HTTPError, ValueError, AttributeError):
        ok = False
    with health.lock:
        health.checked, health.ok = time.monotonic(), ok
    return ok


def login_redirect(reason: str) -> RedirectResponse:
    response = RedirectResponse(f"/inloggen?sso={reason}", status_code=303, headers=NO_STORE)
    _clear_state_cookie(response)
    return response


def mapped_user(db: Session, sub: str) -> User | None:
    """Only a ``sub`` that SSO_USER_MAP names explicitly; never a new account."""
    account = get_settings().sso_user_map.get(sub.strip().lower())
    if not account:
        return None
    user = db.scalar(
        select(User).where((User.id == account) | (func.lower(User.email) == account.lower()))
    )
    return user if user is not None and user.is_active else None


@router.get("/status")
def sso_status():
    """Whether the login page shows the Bonkbox Start button (configured and Start answers)."""
    return JSONResponse({"available": start_reachable()}, headers=NO_STORE)


@router.get("/start")
def sso_start(next: str | None = Query(default=None, max_length=1024)):  # noqa: A002
    if not configured():
        return login_redirect("uit")
    settings = get_settings()
    state = secrets.token_urlsafe(32)
    query = urlencode({"app": settings.sso_app_id, "state": state})
    response = RedirectResponse(
        f"{settings.sso_start_url.rstrip('/')}/sso/authorize?{query}",
        status_code=302,
        headers=NO_STORE,
    )
    _set_state_cookie(response, seal_state(state, safe_next(next), int(time.time())), STATE_SECONDS)
    return response


@router.get("/callback")
def sso_callback(
    request: Request,
    ticket: str = Query(default="", max_length=TICKET_MAX + 1),
    state: str = Query(default="", max_length=256),
    db: Session = Depends(get_db),
):
    ip = client_ip(request)
    try:
        limiter.hit(f"login:ip:{ip}", *FAILED_CALLBACKS)
    except HTTPException:
        return login_redirect("te-vaak")
    now = int(time.time())
    key = ticket_key()
    stored = open_state(request.cookies.get(state_cookie_name()), now)
    settings = get_settings()
    if not configured() or key is None:
        return login_redirect("uit")
    if not STATE_PATTERN.fullmatch(state) or stored is None:
        logger.info(json.dumps({"event": "sso_rejected", "reason": "state"}))
        return login_redirect("mislukt")
    if not hmac.compare_digest(stored["s"].encode(), state.encode()):
        logger.info(json.dumps({"event": "sso_rejected", "reason": "state"}))
        return login_redirect("mislukt")
    sub = verify_ticket(ticket, key, settings.sso_app_id, state, now)
    if sub is None:
        logger.info(json.dumps({"event": "sso_rejected", "reason": "ticket"}))
        return login_redirect("mislukt")
    user = mapped_user(db, sub)
    if user is not None:
        user = lock_user(db, user.id)
    if user is None or not user.is_active:
        logger.info(json.dumps({"event": "sso_rejected", "reason": "user"}))
        return login_redirect("geen-account")
    token = create_session(db, user, request, method="start")
    audit(db, user.id, "auth.sso_login")
    db.commit()
    response = RedirectResponse(safe_next(stored["n"]), status_code=303, headers=NO_STORE)
    set_session_cookie(response, token)
    _clear_state_cookie(response)
    return response
