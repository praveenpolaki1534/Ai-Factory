"""Create local development secrets if they do not exist (12 §9).

- ``deploy/secrets.dev.env``: env secrets shared by api and worker (``AIFP_SESSION_SECRET``).
- ``deploy/secrets/master_public_key.pem`` (api, worker) and ``deploy/secrets/master_key.pem``
  (worker only): the RSA-3072 KEK for sealed credentials (09 SC-14). Compose mounts them as Docker
  secrets and points the ``AIFP_MASTER_*_FILE`` variables at them.

Everything is git-ignored and never reused outside local development. Existing values are kept, so
sessions and sealed credentials survive restarts; delete a file to rotate it (sealed credentials
then have to be entered again). P3 adds the sandbox-runner HMAC secret.

Run with the backend environment (it provides ``cryptography``):
``uv run --project backend python deploy/scripts/dev_secrets.py`` (``just dev-secrets``).
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1]
TARGET = DEPLOY / "secrets.dev.env"
KEY_DIR = DEPLOY / "secrets"
PRIVATE_KEY = KEY_DIR / "master_key.pem"
PUBLIC_KEY = KEY_DIR / "master_public_key.pem"
KEK_BITS = 3072

GENERATORS = {
    "AIFP_SESSION_SECRET": lambda: secrets.token_urlsafe(48),
}


def env_secrets() -> str:
    existing: dict[str, str] = {}
    if TARGET.exists():
        for line in TARGET.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.startswith("#"):
                existing[key.strip()] = value
    missing = [key for key in GENERATORS if key not in existing]
    if not missing:
        return f"{TARGET.name}: up to date"
    lines = ["# Local development secrets: generated, git-ignored, never reused elsewhere (12 §9)."]
    lines += [f"{key}={value}" for key, value in existing.items()]
    lines += [f"{key}={GENERATORS[key]()}" for key in missing]
    TARGET.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return f"{TARGET.name}: generated {', '.join(missing)}"


def master_key_pair() -> str:
    if PRIVATE_KEY.exists() and PUBLIC_KEY.exists():
        return "secrets/master_key.pem, secrets/master_public_key.pem: up to date"
    # Imported here so the error names the fix when run outside the backend environment.
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
    except ImportError as exc:
        msg = "run with the backend environment: uv run --project backend python " + __file__
        raise SystemExit(msg) from exc

    key = rsa.generate_private_key(public_exponent=65537, key_size=KEK_BITS)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    KEY_DIR.mkdir(exist_ok=True)
    # Owner-only from the first byte (POSIX); on Windows the user profile ACLs apply.
    fd = os.open(PRIVATE_KEY, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(private)
    PUBLIC_KEY.write_bytes(public)
    return "secrets/master_key.pem, secrets/master_public_key.pem: generated (RSA-3072)"


def main() -> int:
    sys.stdout.write(env_secrets() + "\n")
    sys.stdout.write(master_key_pair() + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
