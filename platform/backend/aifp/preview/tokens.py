"""Preview exchange tokens (09 SC-35, 08 §D4).

A compact JWS signed with EdDSA (Ed25519). The api holds the private key
(``AIFP_PREVIEW_SIGNING_KEY``); the preview gateway holds only public keys
(``AIFP_PREVIEW_VERIFY_KEYS``) and exchanges a token once for a cookie on the preview's host.

Claims: ``aud = "preview"``, ``pid`` (the preview's public id), ``prj``, ``org``, ``sub`` (the
user), ``iat``, ``exp`` (at most 15 minutes later) and ``jti``.

Keys are the raw 32 bytes in base64 (standard or URL-safe, padding optional): the private key's
seed for the api, the public key for the gateway. ``python -m aifp.preview.tokens`` prints a new
pair.
"""

from __future__ import annotations

import base64
import json
import secrets
import sys
import time
from uuid import UUID

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

AUDIENCE = "preview"
MAX_TTL_S = 15 * 60


class SigningKeyError(ValueError):
    """The configured signing key is not a 32-byte Ed25519 seed in base64."""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    text = value.strip().replace("-", "+").replace("_", "/")
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
    except ValueError as exc:
        raise SigningKeyError("the preview signing key is not base64") from exc


def load_key(value: str) -> Ed25519PrivateKey:
    raw = _decode(value)
    if len(raw) != 32:
        msg = "the preview signing key must be 32 bytes"
        raise SigningKeyError(msg)
    return Ed25519PrivateKey.from_private_bytes(raw)


def public_key(key: Ed25519PrivateKey) -> str:
    """The key the gateway verifies with, as it goes into ``AIFP_PREVIEW_VERIFY_KEYS``."""
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return _b64url(raw)


def issue(
    key: Ed25519PrivateKey,
    *,
    preview_id: str,
    project_id: UUID,
    org_id: UUID,
    user_id: UUID,
    ttl_s: int,
    now: float | None = None,
) -> str:
    issued = int(time.time() if now is None else now)
    claims = {
        "aud": AUDIENCE,
        "pid": preview_id,
        "prj": str(project_id),
        "org": str(org_id),
        "sub": str(user_id),
        "iat": issued,
        "exp": issued + max(1, min(ttl_s, MAX_TTL_S)),
        "jti": secrets.token_urlsafe(16),
    }
    header = _b64url(json.dumps({"alg": "EdDSA", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    signature = key.sign(f"{header}.{payload}".encode("ascii"))
    return f"{header}.{payload}.{_b64url(signature)}"


def new_pair() -> tuple[str, str]:
    """A new (signing key, verify key) pair in the configured format."""
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    return _b64url(seed), public_key(key)


if __name__ == "__main__":
    private, public = new_pair()
    sys.stdout.write(f"AIFP_PREVIEW_SIGNING_KEY={private}\nAIFP_PREVIEW_VERIFY_KEYS={public}\n")
