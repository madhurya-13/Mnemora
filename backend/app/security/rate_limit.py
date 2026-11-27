"""Bounded in-process sliding-window rate limiting.

MNEMORA deploys as a single application process with SQLite by default, so an
in-process limiter is sufficient and adds no infrastructure. The limiter is
explicitly documented as per-process: with multiple workers each worker keeps
its own window. ``max_keys`` bounds memory so a hostile client cannot grow the
store without limit.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from app.config import settings


@dataclass(frozen=True)
class RateLimitRule:
    bucket: str
    limit: int
    window_seconds: int


class SlidingWindowLimiter:
    def __init__(self, max_keys: int) -> None:
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()
        self._max_keys = max_keys

    def check(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int, float]:
        """Return (allowed, remaining, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                bucket = deque()
                self._hits[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(0.0, window_seconds - (now - bucket[0]))
                self._hits.move_to_end(key)
                return False, 0, retry_after
            bucket.append(now)
            self._hits.move_to_end(key)
            while len(self._hits) > self._max_keys:
                self._hits.popitem(last=False)
            return True, max(0, limit - len(bucket)), 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def size(self) -> int:
        with self._lock:
            return len(self._hits)


limiter = SlidingWindowLimiter(settings.rate_limit_store_size)


def client_identity(request: Request) -> str:
    """Use the authenticated owner when available, otherwise the socket peer.

    ``X-Forwarded-For`` is deliberately ignored: without a trusted proxy list
    it is client-controlled and would let a caller evade the limiter.
    """
    user = getattr(request.state, "user_id", None)
    if user:
        return f"user:{user}"
    client = request.client
    host = client.host if client else "unknown"
    return f"ip:{host}"


def enforce(request: Request, rule: RateLimitRule) -> None:
    if not settings.rate_limit_enabled:
        return
    key = f"{rule.bucket}:{client_identity(request)}"
    allowed, remaining, retry_after = limiter.check(
        key, limit=rule.limit, window_seconds=rule.window_seconds
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please slow down and try again.",
            headers={"Retry-After": str(max(1, int(retry_after)))},
        )
    request.state.rate_limit_remaining = remaining


def rate_limit(bucket: str, *, limit_attr: str, window_seconds: int = 60):
    """FastAPI dependency factory bound to a configured limit."""

    def dependency(request: Request) -> None:
        enforce(
            request,
            RateLimitRule(
                bucket=bucket,
                limit=int(getattr(settings, limit_attr)),
                window_seconds=window_seconds,
            ),
        )

    return dependency


chat_rate_limit = rate_limit("chat", limit_attr="chat_rate_limit_per_minute", window_seconds=60)
read_rate_limit = rate_limit("read", limit_attr="read_rate_limit_per_minute", window_seconds=60)
write_rate_limit = rate_limit("write", limit_attr="write_rate_limit_per_minute", window_seconds=60)
auth_rate_limit = rate_limit("auth", limit_attr="auth_rate_limit_per_15_minutes", window_seconds=900)
agent_execute_rate_limit = rate_limit(
    "agent_execute", limit_attr="agent_execute_rate_limit_per_minute", window_seconds=60
)
