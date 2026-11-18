"""Password hashing (bcrypt), access tokens (JWT, HS256) and refresh tokens (opaque, random)."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt

from app.core.config import settings

ALGORITHM = "HS256"
# bcrypt reads at most 72 bytes of a password; longer ones are refused when set.
MAX_PASSWORD_BYTES = 72
REFRESH_TOKEN_BYTES = 32


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt(rounds=settings.BCRYPT_ROUNDS)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("ascii")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("ascii"))
    except ValueError:  # a password over 72 bytes, or a malformed hash
        return False


def create_access_token(subject: str, role: str, minutes: int | None = None) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": subject,
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=minutes or settings.ACCESS_TOKEN_MINUTES),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    """The token's claims; raises ``jwt.PyJWTError`` when it is invalid or expired."""
    claims: dict[str, Any] = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
    return claims


def new_refresh_token() -> str:
    """A refresh token: 256 random bits, URL-safe. It carries nothing; the database knows it."""
    return secrets.token_urlsafe(REFRESH_TOKEN_BYTES)


def hash_refresh_token(token: str) -> str:
    """The SHA-256 of a refresh token, which is all the database keeps of it. A fast hash is
    enough for 256 random bits (nothing to guess), and it can be looked up by an index."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
