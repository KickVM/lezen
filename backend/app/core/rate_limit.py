"""In-memory sliding-window rate limiter for login and mutating requests."""

import time
from collections import deque
from threading import Lock

from fastapi import HTTPException, Request


class RateLimiter:
    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def hit(self, key: str, limit: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                raise HTTPException(
                    status_code=429,
                    detail="Te veel verzoeken achter elkaar. Probeer het later opnieuw.",
                )
            bucket.append(now)


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


def limit_login(request: Request, email: str = "") -> None:
    ip = client_ip(request)
    limiter.hit(f"login:ip:{ip}", limit=20, window_seconds=300)
    if email:
        limiter.hit(f"login:acct:{ip}:{email.strip().lower()}", limit=10, window_seconds=300)


def limit_mutation(request: Request) -> None:
    ip = client_ip(request)
    limiter.hit(f"mut:{ip}", limit=240, window_seconds=60)


def limit_widget(request: Request) -> None:
    """The homescreen widget refreshes a few times per hour; this slows down guessing."""
    ip = client_ip(request)
    limiter.hit(f"widget:ip:{ip}", limit=30, window_seconds=60)
