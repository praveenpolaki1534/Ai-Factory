"""A generated app's own example settings, for the services the platform starts (gates, previews).

A generated backend often reads settings that have no default in code: the super admin it seeds
on start-up, a secret key, an upload directory. Its repository documents them in ``.env.example``
with placeholder values, and its tests log in with those same placeholders. Without them a
started backend seeds no admin, so every API test that logs in fails with 401 and a preview has
no account to log in with.

The values come from the repository, never from the host. The sandbox-runner drops the keys
that steer the runtime, the package tools or the network, and the platform's own values (port,
host, database) always win over the file's.
"""

from __future__ import annotations

from pathlib import Path

EXAMPLE_FILES = (".env.example", ".env.sample", "env.example")
MAX_BYTES = 64 * 1024
MAX_KEYS = 200


def example_env(root: Path) -> dict[str, str]:
    """The usable ``KEY=value`` pairs of the first example env file in ``root`` (see
    :func:`usable`); empty when there is none."""
    for name in EXAMPLE_FILES:
        path = root / name
        try:
            if path.is_file() and path.stat().st_size <= MAX_BYTES:
                values = parse(path.read_text(encoding="utf-8", errors="replace"))
                return {k: v for k, v in values.items() if usable(v)}
        except OSError:
            return {}
    return {}


SIGN_IN_PREFERENCE = ("SUPERADMIN", "SUPER_ADMIN", "ADMIN", "OWNER", "SEED", "DEMO", "TEST")


def sign_in(values: dict[str, str]) -> tuple[str, str] | None:
    """The account a started app seeds from its example settings (``SUPERADMIN_EMAIL`` with
    ``SUPERADMIN_PASSWORD``, ``ADMIN_EMAIL`` with ``ADMIN_PASSWORD``...), so a person knows how
    to sign in to a preview; None when the file names no such pair. These are the repository's
    own placeholder values, never a person's credentials."""
    pairs: list[tuple[int, str, str]] = []
    for key, email in values.items():
        if not key.endswith("_EMAIL") or "@" not in email:
            continue
        prefix = key.removesuffix("_EMAIL")
        password = values.get(f"{prefix}_PASSWORD")
        if not password:
            continue
        rank = next(
            (i for i, word in enumerate(SIGN_IN_PREFERENCE) if word in prefix),
            len(SIGN_IN_PREFERENCE),
        )
        pairs.append((rank, email, password))
    if not pairs:
        return None
    _, email, password = min(pairs, key=lambda pair: pair[0])
    return email, password


def usable(value: str) -> bool:
    """Whether an example value makes sense in a sandbox.

    Example files describe a deployment: ``UPLOAD_DIR=/app/uploads`` is a path inside the
    production image, ``REDIS_URL=redis://redis:6379`` a compose service. Neither exists in a
    sandbox, and both are worse than the app's own default (a relative directory, no cache).
    So absolute paths, URLs and empty values are left out; plain values such as a seed admin's
    email, a password or a mode stay."""
    text = value.strip()
    return bool(text) and not text.startswith(("/", "~", "\\")) and "://" not in text


def parse(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        elif " #" in value:  # an inline comment after an unquoted value
            value = value.split(" #", 1)[0].rstrip()
        if key and key.replace("_", "").isalnum() and key.isupper() and key not in values:
            values[key] = value
        if len(values) >= MAX_KEYS:
            break
    return values
