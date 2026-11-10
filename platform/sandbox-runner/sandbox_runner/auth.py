"""Request signing between the worker and the sandbox-runner (09 SC-18, 08 §C1).

Every ``/v1`` request carries:

- ``X-AIFP-Key-Id``: which shared key signed it (keys rotate with overlap);
- ``X-AIFP-Timestamp``: Unix seconds, within ±60 s of the runner's clock;
- ``X-AIFP-Nonce``: 16 random bytes, hex; each is accepted once within 120 s;
- ``X-AIFP-Signature``: ``hex(HMAC-SHA256(key, ts \\n nonce \\n METHOD \\n path?query \\n
  sha256_hex(body)))``.

The nonce is part of the signed string, so a captured request cannot be replayed under a new
nonce. The same functions are mirrored in the worker's client (``aifp/sandbox/runner.py``); the
two must stay byte-identical.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

SKEW_S = 60
NONCE_TTL_S = 120
MAX_NONCES = 100_000


def canonical(timestamp: str, nonce: str, method: str, path: str, body: bytes) -> bytes:
    digest = hashlib.sha256(body).hexdigest()
    return "\n".join([timestamp, nonce, method.upper(), path, digest]).encode("utf-8")


def sign(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    return hmac.new(
        secret.encode("utf-8"), canonical(timestamp, nonce, method, path, body), hashlib.sha256
    ).hexdigest()


class AuthError(Exception):
    """The request is not authentic; ``reason`` is logged, never returned in detail."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Verifier:
    keys: Mapping[str, str]  # key id -> secret
    seen: dict[str, float] = field(default_factory=dict)

    def verify(
        self,
        headers: Mapping[str, str],
        method: str,
        path: str,
        body: bytes,
        *,
        now: float | None = None,
    ) -> str:
        """Returns the key id, or raises :class:`AuthError`."""
        now = time.time() if now is None else now
        key_id = headers.get("x-aifp-key-id", "")
        timestamp = headers.get("x-aifp-timestamp", "")
        nonce = headers.get("x-aifp-nonce", "")
        signature = headers.get("x-aifp-signature", "")
        secret = self.keys.get(key_id)
        if secret is None:
            raise AuthError("unknown_key")
        if not timestamp.isdigit() or abs(now - int(timestamp)) > SKEW_S:
            raise AuthError("stale_timestamp")
        if len(nonce) != 32 or any(c not in "0123456789abcdef" for c in nonce):
            raise AuthError("bad_nonce")
        expected = sign(secret, timestamp, nonce, method, path, body)
        if not hmac.compare_digest(expected, signature):
            raise AuthError("bad_signature")
        self._expire(now)
        if nonce in self.seen:
            raise AuthError("replayed")
        if len(self.seen) >= MAX_NONCES:
            raise AuthError("replay_cache_full")
        self.seen[nonce] = now + NONCE_TTL_S
        return key_id

    def _expire(self, now: float) -> None:
        if len(self.seen) < 1024 and not any(until <= now for until in self.seen.values()):
            return
        self.seen = {nonce: until for nonce, until in self.seen.items() if until > now}
