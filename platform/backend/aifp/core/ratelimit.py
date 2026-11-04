"""In-process token buckets (13 §1.9).

v1 keeps buckets per ``api`` process; with N instances the effective limit can reach N x nominal,
which 13 §1.9 accepts until Redis-backed limits (P10). Login lockout is persisted in Postgres
(``users.locked_until``) and does not depend on this module.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock

MAX_KEYS = 50_000


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    remaining: int
    retry_after_s: int


class TokenBucketLimiter:
    def __init__(
        self,
        capacity: int,
        per_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.capacity = capacity
        self.rate = capacity / per_seconds
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = Lock()

    def hit(self, key: str) -> Decision:
        now = self._clock()
        with self._lock:
            tokens, updated = self._buckets.get(key, (float(self.capacity), now))
            tokens = min(float(self.capacity), tokens + (now - updated) * self.rate)
            if tokens >= 1:
                tokens -= 1
                self._store(key, tokens, now)
                return Decision(allowed=True, remaining=int(tokens), retry_after_s=0)
            self._store(key, tokens, now)
            wait = math.ceil((1 - tokens) / self.rate)
            return Decision(allowed=False, remaining=0, retry_after_s=max(1, wait))

    def _store(self, key: str, tokens: float, now: float) -> None:
        if len(self._buckets) >= MAX_KEYS and key not in self._buckets:
            # Bound memory under key floods: drop the bucket idle the longest.
            oldest = min(self._buckets, key=lambda k: self._buckets[k][1])
            del self._buckets[oldest]
        self._buckets[key] = (tokens, now)
