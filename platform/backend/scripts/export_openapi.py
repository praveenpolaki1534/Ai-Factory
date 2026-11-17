"""Write the API's OpenAPI document to ``openapi.json`` (consumed by the frontend ``gen:api``).

Usage:
    uv run python scripts/export_openapi.py          # write
    uv run python scripts/export_openapi.py --check  # exit 1 if the committed file is stale (CI)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import SecretStr

from aifp.core.settings import Settings
from aifp.main_api import create_app

OUTPUT = Path(__file__).resolve().parents[1] / "openapi.json"


def render() -> str:
    # The document does not depend on a live database; this URL is never connected to.
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://openapi:unused@127.0.0.1:1/x"),
        session_secret=SecretStr("openapi-export-only-not-a-real-secret-000"),
        # Routes that exist only with a key configured belong in the document too. This is 32
        # zero bytes: it signs nothing, the export only builds the schema.
        preview_signing_key=SecretStr("A" * 43),
        # The terminal ticket is served where a sandbox-runner is configured; nothing is called.
        sandbox_runner_url="http://sandbox-runner.invalid",
        sandbox_runner_key=SecretStr("export:" + "0" * 32),
        # Git import is served where the worker clones through the runner's egress proxy.
        sandbox_backend="runner",
        sandbox_egress=True,
    )
    document = create_app(settings, readiness_checks={}).openapi()
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if openapi.json is out of date")
    args = parser.parse_args()

    rendered = render()
    if args.check:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current != rendered:
            sys.stderr.write(f"{OUTPUT.name} is out of date; run scripts/export_openapi.py\n")
            return 1
        return 0
    OUTPUT.write_text(rendered, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
