"""In-memory sliding-window rate limiter for login and mutating requests.

The backend runs as one uvicorn process, so one in-memory limiter covers every request.
"""

import ipaddress
import time
from collections import deque
from threading import Lock

from fastapi import HTTPException, Request

from app.core.config import get_settings

# Login: per address, per address and account, and per account over all addresses. The last one
# bounds guessing from many addresses; it is generous so a stranger cannot easily lock the owner
# out for long.
LOGIN_PER_IP = (20, 300)
LOGIN_PER_IP_ACCOUNT = (10, 300)
LOGIN_PER_ACCOUNT = (100, 3600)
SWEEP_SECONDS = 60


def wait_text(seconds: int) -> str:
    """"Probeer het over N minuten opnieuw." (rounded up; under a minute: "over een minuut")."""
    minutes = max(1, -(-seconds // 60))
    return (
        "Probeer het over een minuut opnieuw."
        if minutes == 1
        else f"Probeer het over {minutes} minuten opnieuw."
    )


class RateLimiter:
    def __init__(self) -> None:
        self._buckets: dict[str, tuple[int, deque[float]]] = {}
        self._lock = Lock()
        self._swept = time.monotonic()

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._swept = time.monotonic()

    def __len__(self) -> int:
        return len(self._buckets)

    def _sweep(self, now: float) -> None:
        """Forget buckets whose newest hit is older than their window (one pass per minute)."""
        if now - self._swept < SWEEP_SECONDS:
            return
        self._swept = now
        stale = [
            key
            for key, (window, bucket) in self._buckets.items()
            if not bucket or bucket[-1] <= now - window
        ]
        for key in stale:
            del self._buckets[key]

    def hit(self, key: str, limit: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            self._sweep(now)
            _, bucket = self._buckets.setdefault(key, (window_seconds, deque()))
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                wait = max(1, int(bucket[len(bucket) - limit] + window_seconds - now + 0.999))
                raise HTTPException(
                    status_code=429,
                    detail=f"Te veel verzoeken achter elkaar. {wait_text(wait)}",
                    headers={"Retry-After": str(wait)},
                )
            bucket.append(now)

    def retry_after(self, key: str, limit: int, window_seconds: int) -> int:
        """Seconds until ``key`` has room again (0 = room now). Records nothing."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            entry = self._buckets.get(key)
            if entry is None:
                return 0
            bucket = entry[1]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) < limit:
                return 0
            return max(1, int(bucket[len(bucket) - limit] + window_seconds - now + 0.999))

    def record(self, key: str, window_seconds: int) -> None:
        """Count one attempt without checking the limit (for failures found afterwards)."""
        now = time.monotonic()
        with self._lock:
            self._sweep(now)
            _, bucket = self._buckets.setdefault(key, (window_seconds, deque()))
            bucket.append(now)


limiter = RateLimiter()


def _ip(value: str) -> str:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return ""


def client_ip(request: Request) -> str:
    """The visitor's address. With ``CLIENT_IP_HEADER`` only that header counts (a visitor can
    put anything in X-Forwarded-For); without it the first X-Forwarded-For entry, as before."""
    direct = request.client.host if request.client else "unknown"
    header = get_settings().client_ip_header.strip().lower()
    if header:
        return _ip(request.headers.get(header, "")) or direct
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    return direct


def limit_login(request: Request, email: str = "") -> None:
    ip = client_ip(request)
    limiter.hit(f"login:ip:{ip}", *LOGIN_PER_IP)
    if email:
        account = email.strip().lower()
        limiter.hit(f"login:acct:{ip}:{account}", *LOGIN_PER_IP_ACCOUNT)
        limiter.hit(f"login:acct:{account}", *LOGIN_PER_ACCOUNT)


def limit_mutation(request: Request) -> None:
    ip = client_ip(request)
    limiter.hit(f"mut:{ip}", limit=240, window_seconds=60)


def limit_widget(request: Request) -> None:
    """The homescreen widget refreshes a few times per hour; this slows down guessing."""
    ip = client_ip(request)
    limiter.hit(f"widget:ip:{ip}", limit=30, window_seconds=60)
