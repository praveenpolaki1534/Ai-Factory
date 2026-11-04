"""Credential primitives (09 SC-01, SC-03, SC-04). Framework-free and side-effect free.

- Passwords: argon2id with the SC-01 parameters, NFKC-normalised, rehashed on login when the
  parameters change. Unknown accounts still pay for one verification (SC-02 timing parity).
- Opaque tokens (sessions, one-time tokens): 32 random bytes, base64url; only SHA-256 is stored.
- CSRF: ``HMAC-SHA256(session_secret, session_id)``, compared in constant time.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import secrets
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128
TOKEN_BYTES = 32

_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16)
# Verified against when the account does not exist, so both paths cost one argon2 verification.
_DUMMY_HASH = _hasher.hash("aifp-dummy-password-for-timing-parity")


class PasswordPolicyError(ValueError):
    """The password violates SC-01. The message is safe to show to the user."""


def normalize_password(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


@lru_cache(maxsize=1)
def _breached_passwords() -> frozenset[str]:
    text = resources.files("aifp.core.data").joinpath("breached_passwords.txt").read_text("utf-8")
    return frozenset(
        line.strip().lower()
        for line in text.splitlines()
        if line.strip() and not line.startswith("#")
    )


def check_password_policy(password: str) -> str:
    """Return the normalised password or raise :class:`PasswordPolicyError`."""
    normalized = normalize_password(password)
    if len(normalized) < PASSWORD_MIN_LENGTH:
        msg = f"Password must be at least {PASSWORD_MIN_LENGTH} characters"
        raise PasswordPolicyError(msg)
    if len(normalized) > PASSWORD_MAX_LENGTH:
        msg = f"Password must be at most {PASSWORD_MAX_LENGTH} characters"
        raise PasswordPolicyError(msg)
    if normalized.lower() in _breached_passwords():
        msg = "This password appears in known data breaches; choose another one"
        raise PasswordPolicyError(msg)
    return normalized


def hash_password(password: str) -> str:
    return _hasher.hash(normalize_password(password))


@dataclass(frozen=True, slots=True)
class PasswordCheck:
    ok: bool
    needs_rehash: bool = False


def verify_password(password_hash: str | None, password: str) -> PasswordCheck:
    """Verify a password. ``password_hash=None`` checks a dummy hash and always returns not-ok."""
    candidate = normalize_password(password)
    if password_hash is None:
        with contextlib.suppress(VerificationError):
            _hasher.verify(_DUMMY_HASH, candidate)
        return PasswordCheck(ok=False)
    try:
        _hasher.verify(password_hash, candidate)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return PasswordCheck(ok=False)
    return PasswordCheck(ok=True, needs_rehash=_hasher.check_needs_rehash(password_hash))


def new_token() -> tuple[str, bytes]:
    """A new opaque token and the SHA-256 digest to store."""
    raw = secrets.token_urlsafe(TOKEN_BYTES)
    return raw, hash_token(raw)


def hash_token(raw: str) -> bytes:
    return hashlib.sha256(raw.encode("utf-8")).digest()


def csrf_token(secret: str, session_id: str) -> str:
    return hmac.new(secret.encode("utf-8"), session_id.encode("utf-8"), hashlib.sha256).hexdigest()


def csrf_matches(secret: str, session_id: str, presented: str | None) -> bool:
    if not presented:
        return False
    return hmac.compare_digest(csrf_token(secret, session_id), presented)
