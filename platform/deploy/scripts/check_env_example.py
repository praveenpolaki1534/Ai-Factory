"""Fail if deploy/.env.example and the keys the code reads have drifted apart (12 §8, §13).

Sources of truth (stdlib only, no project imports, so CI can run it with any Python 3.12+):
- backend and sandbox-runner: fields of each ``class Settings`` (env prefix ``AIFP_``)
- preview-gateway: ``"AIFP_*"`` string literals in ``src/config.ts``
- docker-compose interpolations ``${AIFP_*}`` and ``process.env.VITE_*`` in the Vite config

``<KEY>_FILE`` secret variants are documented once in the header comment, not per key.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[2]
ENV_EXAMPLE = PLATFORM / "deploy" / ".env.example"

SETTINGS_FILES = (
    PLATFORM / "backend" / "aifp" / "core" / "settings.py",
    PLATFORM / "sandbox-runner" / "sandbox_runner" / "settings.py",
)
GATEWAY_CONFIG = PLATFORM / "preview-gateway" / "src" / "config.ts"
COMPOSE_FILE = PLATFORM / "deploy" / "docker-compose.dev.yml"
VITE_CONFIG = PLATFORM / "frontend" / "vite.config.ts"

_TS_KEY = re.compile(r'"(AIFP_[A-Z0-9_]+)"')
_COMPOSE_VAR = re.compile(r"\$\{(AIFP_[A-Z0-9_]+)(?::-[^}]*)?\}")
_VITE_VAR = re.compile(r"process\.env\.(VITE_[A-Z0-9_]+)")
_EXAMPLE_KEY = re.compile(r"^([A-Z][A-Z0-9_]*)=", re.MULTILINE)


def settings_keys(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Settings":
            return {
                f"AIFP_{stmt.target.id.upper()}"
                for stmt in node.body
                if isinstance(stmt, ast.AnnAssign)
                and isinstance(stmt.target, ast.Name)
                and stmt.target.id != "model_config"
            }
    msg = f"{path}: class Settings not found"
    raise SystemExit(msg)


def used_keys() -> dict[str, set[str]]:
    sources: dict[str, set[str]] = {}
    for path in SETTINGS_FILES:
        sources[str(path.relative_to(PLATFORM))] = settings_keys(path)
    gateway = {k for k in _TS_KEY.findall(GATEWAY_CONFIG.read_text(encoding="utf-8"))}
    sources[str(GATEWAY_CONFIG.relative_to(PLATFORM))] = {
        k for k in gateway if not k.endswith("_FILE")
    }
    sources[str(COMPOSE_FILE.relative_to(PLATFORM))] = set(
        _COMPOSE_VAR.findall(COMPOSE_FILE.read_text(encoding="utf-8"))
    )
    sources[str(VITE_CONFIG.relative_to(PLATFORM))] = set(
        _VITE_VAR.findall(VITE_CONFIG.read_text(encoding="utf-8"))
    )
    return sources


def main() -> int:
    documented = set(_EXAMPLE_KEY.findall(ENV_EXAMPLE.read_text(encoding="utf-8")))
    sources = used_keys()
    used = set().union(*sources.values())

    missing = sorted(used - documented)
    unused = sorted(documented - used)
    for key in missing:
        where = ", ".join(sorted(src for src, keys in sources.items() if key in keys))
        sys.stderr.write(f"missing from .env.example: {key} (read by {where})\n")
    for key in unused:
        sys.stderr.write(f"documented in .env.example but read by no code: {key}\n")
    if missing or unused:
        return 1
    sys.stdout.write(f".env.example OK: {len(used)} keys\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
