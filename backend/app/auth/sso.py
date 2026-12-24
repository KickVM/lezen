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
from fastapi import APIRouter, Depends, Query, Request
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
# Failed callbacks count against the same per-address limit as wrong passwords; a successful
# callback does not use up a place.
FAILED_CALLBACKS = (20, 300)
STATE_MAX = 256
MAX_ATTEMPTS = 3
STATE_COOKIE_MAX = 4096
ARTICLE_NEXT = re.compile(
    r"/\?artikel=([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)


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


def _seal(attempts: list[dict]) -> str:
    body = b64u(json.dumps({"a": attempts}, separators=(",", ":")).encode())
    return f"{body}.{_state_mac(body)}"


def seal_state(state: str, next_path: str, now: int) -> str:
    """A state cookie with one pending attempt."""
    return _seal([{"s": state, "n": next_path, "e": now + STATE_SECONDS}])


def _valid_attempt(item, now: int) -> bool:
    return (
        isinstance(item, dict)
        and isinstance(item.get("s"), str)
        and isinstance(item.get("n"), str)
        and isinstance(item.get("e"), int)
        and item["e"] >= now
    )


def open_attempts(value: str | None, now: int) -> list[dict]:
    """The pending, unexpired attempts in the state cookie (oldest first); [] when invalid.

    Several tabs may start a login at the same time; each keeps its own attempt, so the answer
    to one tab never spends the attempt of another. A cookie from before this change holds one
    attempt as a plain object."""
    if not value or "." not in value or len(value) > STATE_COOKIE_MAX:
        return []
    body, mac = value.rsplit(".", 1)
    if not hmac.compare_digest(_state_mac(body).encode(), mac.encode()):
        return []
    try:
        data = json.loads(b64u_decode(body))
    except (ValueError, UnicodeDecodeError):
        return []
    items = data.get("a") if isinstance(data, dict) and "a" in data else [data]
    if not isinstance(items, list):
        return []
    return [item for item in items if _valid_attempt(item, now)][-MAX_ATTEMPTS:]


def open_state(value: str | None, now: int) -> dict | None:
    """The newest pending attempt, or None."""
    attempts = open_attempts(value, now)
    return attempts[-1] if attempts else None


def matching_attempt(attempts: list[dict], state: str) -> dict | None:
    if not STATE_PATTERN.fullmatch(state):
        return None
    for item in attempts:
        if hmac.compare_digest(item["s"].encode(), state.encode()):
            return item
    return None


def article_of(next_path: str) -> str | None:
    """The article id of a widget deep link (``/?artikel=<uuid>``), otherwise None."""
    match = ARTICLE_NEXT.fullmatch(next_path)
    return match.group(1).lower() if match else None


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


LEAVE = object()  # login_redirect: do not touch the state cookie


def login_redirect(
    reason: str, attempts=None, next_path: str | None = None, wait: int = 0
) -> RedirectResponse:
    """Back to the login page with a reason. ``attempts`` are the attempts that stay pending (the
    cookie is cleared when there are none, left alone with ``LEAVE``); ``next_path`` comes only
    from a matching attempt, so only a validated article id goes along."""
    query = {"sso": reason}
    article = article_of(next_path) if next_path else None
    if article:
        query["artikel"] = article
    if wait:
        query["wacht"] = str(wait)
    response = RedirectResponse(f"/inloggen?{urlencode(query)}", status_code=303, headers=NO_STORE)
    if attempts is not LEAVE:
        keep_attempts(response, attempts or [])
    return response


def keep_attempts(response, attempts: list[dict]) -> None:
    if attempts:
        newest = max(item["e"] for item in attempts)
        _set_state_cookie(response, _seal(attempts), max(1, newest - int(time.time())))
    else:
        _clear_state_cookie(response)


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
def sso_start(request: Request, next: str | None = Query(default=None)):  # noqa: A002
    if not configured():
        return login_redirect("uit")
    settings = get_settings()
    now = int(time.time())
    state = secrets.token_urlsafe(32)
    query = urlencode({"app": settings.sso_app_id, "state": state})
    response = RedirectResponse(
        f"{settings.sso_start_url.rstrip('/')}/sso/authorize?{query}",
        status_code=302,
        headers=NO_STORE,
    )
    pending = open_attempts(request.cookies.get(state_cookie_name()), now)[-(MAX_ATTEMPTS - 1) :]
    attempt = {"s": state, "n": safe_next(next), "e": now + STATE_SECONDS}
    _set_state_cookie(response, _seal([*pending, attempt]), STATE_SECONDS)
    return response


@router.get("/callback")
def sso_callback(
    request: Request,
    ticket: str = Query(default=""),
    state: str = Query(default=""),
    db: Session = Depends(get_db),
):
    # Lengths are checked here and not by FastAPI, so a too long field also gets this redirect
    # (with no-store) and not a bare 422 that echoes the input.
    ip = client_ip(request)
    now = int(time.time())
    attempts = open_attempts(request.cookies.get(state_cookie_name()), now)
    match = matching_attempt(attempts, state) if len(state) <= STATE_MAX else None
    # The attempts of other tabs stay; only the answered one is spent.
    others = [item for item in attempts if item is not match]
    next_path = match["n"] if match else None
    wait = limiter.retry_after(f"login:ip:{ip}", *FAILED_CALLBACKS)
    if wait:
        return login_redirect("te-vaak", LEAVE, next_path, wait=max(1, -(-wait // 60)))

    def rejected(reason: str, shown: str = "mislukt", keep=others):
        limiter.record(f"login:ip:{ip}", FAILED_CALLBACKS[1])
        if reason:
            logger.info(json.dumps({"event": "sso_rejected", "reason": reason}))
        return login_redirect(shown, keep, next_path)

    key = ticket_key()
    settings = get_settings()
    if not configured() or key is None:
        return login_redirect("uit")
    if match is None:
        # Not this browser's attempt (or a stale one): leave the pending attempts alone.
        return rejected("state", keep=LEAVE)
    if len(ticket) > TICKET_MAX:
        return rejected("ticket")
    sub = verify_ticket(ticket, key, settings.sso_app_id, state, now)
    if sub is None:
        return rejected("ticket")
    user = mapped_user(db, sub)
    if user is not None:
        user = lock_user(db, user.id)
    if user is None or not user.is_active:
        return rejected("user", "geen-account")
    token = create_session(db, user, request, method="start")
    audit(db, user.id, "auth.sso_login")
    db.commit()
    response = RedirectResponse(safe_next(match["n"]), status_code=303, headers=NO_STORE)
    set_session_cookie(response, token)
    keep_attempts(response, others)
    return response
