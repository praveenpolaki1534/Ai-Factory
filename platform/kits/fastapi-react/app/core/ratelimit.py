"""Rate limits: a fixed window per client and scope (a route, or a group of them).

Shared through Redis when ``REDIS_URL`` is set, so every process counts the same attempts; each
process counts on its own otherwise (development and tests). When Redis cannot be reached the
request is let through and the failure logged: a down cache must not lock everybody out.

Guard a route with a dependency::

    @router.post("/login", dependencies=[Depends(rate_limit("auth"))])

Every sign-in, sign-up, password and token endpoint, and anything that sends email or calls a
paid API, needs one.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any, Protocol

from fastapi import HTTPException, Request, status

from app.core.config import settings

log = logging.getLogger(__name__)


class _Backend(Protocol):
    def hit(self, key: str, window_s: int) -> tuple[int, float]:
        """Count one attempt; ``(attempts in this window, seconds until it resets)``."""
        ...

    def clear(self) -> None: ...


class MemoryBackend:
    MAX_KEYS = 10_000

    def __init__(self) -> None:
        self._hits: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, window_s: int) -> tuple[int, float]:
        now = time.monotonic()
        with self._lock:
            count, resets = self._hits.get(key, (0, now + window_s))
            if now >= resets:
                count, resets = 0, now + window_s
            count += 1
            self._hits[key] = (count, resets)
            if len(self._hits) > self.MAX_KEYS:
                self._hits = {k: v for k, v in self._hits.items() if v[1] > now}
            return count, resets - now

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


class RedisBackend:
    def __init__(self, url: str) -> None:
        import redis  # only needed when REDIS_URL is set

        self._client: Any = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)

    def hit(self, key: str, window_s: int) -> tuple[int, float]:
        pipe = self._client.pipeline()
        pipe.incr(key)
        pipe.expire(key, window_s, nx=True)
        pipe.ttl(key)
        count, _, ttl = pipe.execute()
        return int(count), float(ttl if ttl and ttl > 0 else window_s)

    def clear(self) -> None:  # tests only
        for key in self._client.scan_iter("ratelimit:*"):
            self._client.delete(key)


@lru_cache(maxsize=1)
def limiter() -> _Backend:
    return RedisBackend(settings.REDIS_URL) if settings.REDIS_URL else MemoryBackend()


def rate_limit(
    scope: str, limit: int | None = None, window_s: int | None = None
) -> Callable[[Request], None]:
    """A dependency allowing ``limit`` requests per client per ``window_s`` seconds on ``scope``
    (the sign-in limits of the settings by default); ``429`` with ``Retry-After`` beyond."""

    def check(request: Request) -> None:
        if settings.RATE_LIMIT_SCALE <= 0:  # 0 turns rate limiting off (local tooling only)
            return
        allowed = math.ceil((limit or settings.AUTH_RATE_LIMIT) * settings.RATE_LIMIT_SCALE)
        window = window_s or settings.AUTH_RATE_WINDOW_S
        client = request.client.host if request.client else "unknown"
        try:
            count, resets_in = limiter().hit(f"ratelimit:{scope}:{client}", window)
        except Exception:  # noqa: BLE001 - a down Redis must not lock everybody out
            log.warning("rate limit unavailable; request allowed", exc_info=True)
            return
        if count > allowed:
            log.info("rate limit hit", extra={"scope": scope, "client": client})
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many attempts; wait a moment and try again",
                headers={"Retry-After": str(max(1, math.ceil(resets_in)))},
            )

    return check
