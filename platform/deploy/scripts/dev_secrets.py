"""Create `deploy/secrets.dev.env` for the local stack if it does not exist (12 §9). Stdlib only.

The file is git-ignored and never reused outside local development. Existing values are kept, so
sessions survive restarts; delete the file to rotate. Keys are added as the features that read them
land (P1 E1.7 adds the credential master key pair, P3 the sandbox-runner HMAC secret).
"""

from __future__ import annotations

import secrets
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "secrets.dev.env"

GENERATORS = {
    "AIFP_SESSION_SECRET": lambda: secrets.token_urlsafe(48),
}


def main() -> int:
    existing: dict[str, str] = {}
    if TARGET.exists():
        for line in TARGET.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.startswith("#"):
                existing[key.strip()] = value
    missing = [key for key in GENERATORS if key not in existing]
    if not missing:
        sys.stdout.write(f"{TARGET.name}: up to date\n")
        return 0
    lines = ["# Local development secrets: generated, git-ignored, never reused elsewhere (12 §9)."]
    lines += [f"{key}={value}" for key, value in existing.items()]
    lines += [f"{key}={GENERATORS[key]()}" for key in missing]
    TARGET.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    sys.stdout.write(f"{TARGET.name}: generated {', '.join(missing)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
