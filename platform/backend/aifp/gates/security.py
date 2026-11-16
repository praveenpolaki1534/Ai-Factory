"""The ``security`` gate, basic (08 §B2, 04 §11.6): committed secrets and vulnerable dependencies.

1. **Secret scan** of the commit's tracked files with the platform's credential rules (the ones
   that redact documents and block exports, 09 SC-38/SC-44). A hit, or a secret-bearing file such
   as ``.env`` or a private key in the repository, blocks. Findings name the path and the rule,
   never the value.
2. **Dependency audit** with the stack's own tool (``pip-audit``, ``npm audit``), where the
   sandbox can reach the advisory database. ``critical`` and ``high`` block; lower severities and
   advisories without a severity are warnings. When the audit cannot run, the gate says so and is
   at most ``warn``: it never reports dependencies as checked when they were not.

gitleaks, SAST and the ``security`` role's own findings join in the full gate (P8).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from aifp.exports import rules
from aifp.security.injection_scan import credential_lines

MAX_FILES = 5000
MAX_BLOCKERS = 50
BLOCKING_SEVERITIES = frozenset({"critical", "high"})
_NOTHING = rules.Options()


@dataclass(slots=True)
class Audit:
    """One stack's dependency audit."""

    tool: str
    ran: bool
    reason: str | None = None
    blockers: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)


def scan_files(files: Mapping[str, bytes]) -> list[dict[str, Any]]:
    """Blockers for the tracked files of a commit: secret-bearing files and credential hits."""
    blockers: list[dict[str, Any]] = []
    for path in sorted(files):
        reason = rules.exclusion(path, _NOTHING)
        if reason == "secret_file":
            blockers.append(
                {
                    "id": f"secret-{len(blockers) + 1}",
                    "severity": "error",
                    "source": "secret_scan",
                    "file": path,
                    "summary": f"{path} is a secret-bearing file and must not be in the repository",
                    "rules": ["secret_file"],
                }
            )
            continue
        if reason is not None:
            continue  # build output or internal state: not source, not scanned
        verdict, hits = rules.scan(path, files[path])
        if verdict == "secret_file":
            hits = ("registry_credentials",)
        if hits:
            # Where each rule fired, so the fix does not have to guess (the value is never shown).
            lines = credential_lines(files[path].decode("utf-8", "replace"))[:20]
            where = ", ".join(f"line {line}: {rule}" for line, rule in lines)
            blockers.append(
                {
                    "id": f"secret-{len(blockers) + 1}",
                    "severity": "error",
                    "source": "secret_scan",
                    "file": path,
                    "line": lines[0][0] if lines else None,
                    "summary": f"{path} contains a credential ({where or ', '.join(hits)})",
                    "rules": list(hits),
                }
            )
    return blockers[:MAX_BLOCKERS]


def _vuln(
    tool: str,
    package: str,
    version: str | None,
    advisory: str,
    severity: str | None,
    fix: str | None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "severity": "error" if severity in BLOCKING_SEVERITIES else "warning",
        "source": "dependency_audit",
        "tool": tool,
        "package": package,
        "advisory": advisory,
        "summary": f"{package}{f' {version}' if version else ''} is affected by {advisory}"
        + (f" ({severity})" if severity else "")
        + (f"; fixed in {fix}" if fix else ""),
    }
    if severity:
        item["vulnerability_severity"] = severity
    return item


def _split(tool: str, found: list[dict[str, Any]]) -> Audit:
    audit = Audit(tool, ran=True)
    for item in found:
        (audit.blockers if item["severity"] == "error" else audit.warnings).append(item)
    return audit


def _json(output: str) -> Any:
    """The JSON document in a tool's output (tools may print notices around it)."""
    start = output.find("{")
    if start < 0:
        return None
    try:
        return json.loads(output[start : output.rfind("}") + 1])
    except ValueError:
        return None


def parse_pip_audit(output: str) -> Audit:
    """``pip-audit -f json``: ``{"dependencies": [{"name", "version", "vulns": [...]}]}``. Its
    advisories carry no severity, so they are warnings."""
    document = _json(output)
    dependencies = document.get("dependencies") if isinstance(document, dict) else None
    if not isinstance(dependencies, list):
        return Audit("pip-audit", ran=False, reason="pip-audit produced no report")
    found: list[dict[str, Any]] = []
    for dependency in dependencies:
        if not isinstance(dependency, dict):
            continue
        for vuln in dependency.get("vulns") or []:
            if not isinstance(vuln, dict):
                continue
            fixes = vuln.get("fix_versions") or []
            found.append(
                _vuln(
                    "pip-audit",
                    str(dependency.get("name", "?")),
                    str(dependency["version"]) if dependency.get("version") else None,
                    str(vuln.get("id", "advisory")),
                    None,
                    str(fixes[0]) if fixes else None,
                )
            )
    return _split("pip-audit", found)


def parse_npm_audit(output: str) -> Audit:
    """``npm audit --json``: ``{"vulnerabilities": {name: {"severity", "range", ...}}}``."""
    document = _json(output)
    vulnerabilities = document.get("vulnerabilities") if isinstance(document, dict) else None
    if not isinstance(vulnerabilities, dict):
        return Audit("npm audit", ran=False, reason="npm audit produced no report")
    found: list[dict[str, Any]] = []
    for name, entry in sorted(vulnerabilities.items()):
        if not isinstance(entry, dict):
            continue
        via = [v for v in entry.get("via") or [] if isinstance(v, dict)]
        advisory = str(via[0].get("url") or via[0].get("title")) if via else "an advisory"
        severity = str(entry.get("severity") or "").lower() or None
        fix = entry.get("fixAvailable")
        fixed = str(fix.get("version")) if isinstance(fix, dict) and fix.get("version") else None
        found.append(
            _vuln(
                "npm audit", name, str(entry.get("range") or "") or None, advisory, severity, fixed
            )
        )
    return _split("npm audit", found)


PARSERS = {"pip-audit": parse_pip_audit, "npm audit": parse_npm_audit}
