"""Probe the dev stack's health endpoints and print one line per service (stdlib only).

Exit status is non-zero if any probe fails, so it doubles as the M0 smoke check (10 §5).
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

PROBES = (
    ("api /healthz", "http://localhost:8000/healthz"),
    ("api /readyz", "http://localhost:8000/readyz"),
    ("web -> api (Vite proxy)", "http://localhost:5173/healthz"),
    ("preview-gateway /healthz", "http://localhost:8200/healthz"),
)


def probe(url: str) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - fixed local URLs
            body = json.loads(response.read() or b"null")
            return True, f"HTTP {response.status} {json.dumps(body, separators=(',', ':'))}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code} {exc.read(300).decode('utf-8', 'replace')}"
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        return False, f"unreachable ({exc})"


def main() -> int:
    failures = 0
    for name, url in PROBES:
        ok, detail = probe(url)
        failures += not ok
        sys.stdout.write(f"{'OK  ' if ok else 'FAIL'}  {name:<26} {detail}\n")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
