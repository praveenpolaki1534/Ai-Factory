"""Retry policy: the single source of LLM retries; SDK retries are off (06 §3.3, §7.1).

- ``RateLimited``: up to 3 retries, waiting ``retry-after`` (capped at 60 s) when the provider sent
  it, else the exponential backoff below.
- ``Overloaded``, ``ProviderUnavailable``: up to 3 retries, exponential backoff (base 1 s, factor 2,
  cap 30 s) with full jitter.
- Everything else: never retried.

``ContextTooLarge`` is not retried here: the ContextBuilder shrinks the context once and the
gateway re-issues the call (07 §5.6). After the retries, the caller moves along the fallback chain.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from aifp.llm.types import LLMError, RateLimited


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_retries: int = 3
    base_s: float = 1.0
    factor: float = 2.0
    cap_s: float = 30.0
    retry_after_cap_s: float = 60.0

    def delay_s(self, error: LLMError, retry_no: int, rng: random.Random) -> float | None:
        """Seconds to wait before retry ``retry_no`` (1-based), or None when not to retry."""
        if not error.retryable or retry_no > self.max_retries:
            return None
        if isinstance(error, RateLimited) and error.retry_after_s is not None:
            return min(error.retry_after_s, self.retry_after_cap_s)
        ceiling = min(self.cap_s, self.base_s * self.factor ** (retry_no - 1))
        return rng.uniform(0.0, ceiling)  # full jitter
