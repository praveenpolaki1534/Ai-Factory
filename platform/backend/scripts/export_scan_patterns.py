"""Write the injection scanner's pattern table to ``aifp/security/patterns.json``.

The table comes from the CLI scanner (``skills/aif-skill-generator/scripts/security-scan.py``,
09 SC-38), so the platform and the CLI flag the same things. The backend ships the snapshot
because its image does not contain ``skills/``.

    uv run python scripts/export_scan_patterns.py          # write
    uv run python scripts/export_scan_patterns.py --check  # exit 1 if the snapshot is stale
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
SCANNER = BACKEND.parents[1] / "skills" / "aif-skill-generator" / "scripts" / "security-scan.py"
OUTPUT = BACKEND / "aifp" / "security" / "patterns.json"


def table() -> list[dict[str, Any]]:
    spec = importlib.util.spec_from_file_location("aif_security_scan", SCANNER)
    if spec is None or spec.loader is None:
        msg = f"cannot load {SCANNER}"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no __pycache__ in skills/
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return [
        {
            "pattern": regex.pattern,
            "flags": int(regex.flags),
            "severity": severity,
            "description": description,
        }
        for regex, severity, description in module.THREAT_PATTERNS
    ]


def render() -> str:
    return (
        json.dumps({"schema_version": 1, "patterns": table()}, indent=1, ensure_ascii=False) + "\n"
    )


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.is_file() else ""
        if current != text:
            sys.stderr.write("aifp/security/patterns.json is stale; run export_scan_patterns.py\n")
            return 1
        return 0
    OUTPUT.write_text(text, encoding="utf-8", newline="\n")
    sys.stdout.write(f"wrote {OUTPUT} ({len(table())} patterns)\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
