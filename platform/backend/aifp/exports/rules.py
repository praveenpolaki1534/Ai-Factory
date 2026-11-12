"""What an export may contain (09 SC-44). Pure functions over paths and file contents.

1. **Exclusions**, always applied: secret-bearing files, dependency and build outputs, logs,
   and everything under ``.ai-factory/`` except the CLI-compatible context files (14 §10).
2. **Secret scan** of the files that remain, with the platform's credential rules (the same ones
   that redact documents on ingest, SC-38). A finding names the path and the rule, never the
   value.

gitleaks, the hashes of the organization's own credentials and per-finding overrides arrive with
the full pipeline in P9; until then any finding blocks the export.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from aifp.security.injection_scan import redact

# A text file larger than this is not scanned and therefore not exported.
MAX_SCANNED_BYTES = 2 * 1024 * 1024
MAX_REPORTED = 200

_SECRET_NAMES = (
    "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.kdbx", "id_rsa*", "id_ed25519*",
)  # fmt: skip
_ENV_EXAMPLES = frozenset({".env.example", ".env.sample", ".env.template"})
_AUTH_CONFIGS = frozenset({".npmrc", ".pypirc", "nuget.config"})
_OUTPUT_DIRS = frozenset(
    {
        ".git", "node_modules", ".venv", "venv", "vendor", "target", "dist", "build", "coverage",
        "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".next", ".turbo", ".cache",
    }
)  # fmt: skip
_DOTNET_DIRS = frozenset({"bin", "obj"})
_CONTEXT_FILES = frozenset({"DESCRIPTION.md", "ARCHITECTURE.md", "ROADMAP.md", "RULES.md"})
_CONTEXT_DIRS = frozenset({"plans", "rules"})
_TEST_DIRS = frozenset({"tests", "test", "__tests__", "e2e"})
_TEST_NAMES = ("test_*.py", "*_test.py", "*.test.*", "*.spec.*", "conftest.py")


@dataclass(frozen=True, slots=True)
class Options:
    include_ai_factory_context: bool = True
    include_reports: bool = True
    include_tests: bool = True


@dataclass(frozen=True, slots=True)
class Finding:
    path: str
    rules: tuple[str, ...]


@dataclass(slots=True)
class Plan:
    """The files an export contains and why the others were left out."""

    included: list[str] = field(default_factory=list)
    excluded: dict[str, str] = field(default_factory=dict)  # path -> reason
    findings: list[Finding] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return bool(self.findings)


def exclusion(path: str, options: Options) -> str | None:
    """Why ``path`` never goes into an export, or None."""
    parts = PurePosixPath(path).parts
    name = parts[-1] if parts else ""
    lower = name.lower()
    dirs = parts[:-1]
    if parts and parts[0] == ".ai-factory":
        allowed = len(parts) == 2 and name in _CONTEXT_FILES
        allowed = allowed or (len(parts) >= 3 and parts[1] in _CONTEXT_DIRS)
        if not allowed:
            return "internal"
        return None if options.include_ai_factory_context else "context_not_requested"
    if (lower == ".env" or lower.startswith(".env.")) and lower not in _ENV_EXAMPLES:
        return "secret_file"
    if any(fnmatch.fnmatchcase(lower, pattern) for pattern in _SECRET_NAMES):
        return "secret_file"
    if any(d in _OUTPUT_DIRS for d in dirs) or (dirs and any(d in _DOTNET_DIRS for d in dirs[:1])):
        return "build_output"
    if lower.endswith(".log"):
        return "log"
    if not options.include_tests and (
        any(d in _TEST_DIRS for d in dirs)
        or any(fnmatch.fnmatchcase(lower, pattern) for pattern in _TEST_NAMES)
    ):
        return "tests_not_requested"
    return None


def _has_auth_entry(text: str) -> bool:
    lowered = text.lower()
    return any(
        marker in lowered for marker in ("_authtoken", "_auth=", "password", "cleartextpassword")
    )


def scan(path: str, content: bytes) -> tuple[str | None, tuple[str, ...]]:
    """``(exclusion reason, rules that fired)`` for a file that passed the path rules."""
    if b"\0" in content[:8192]:
        return None, ()  # binary: nothing to scan with text rules
    if len(content) > MAX_SCANNED_BYTES:
        return "too_large_to_scan", ()
    text = content.decode("utf-8", "replace")
    if PurePosixPath(path).name.lower() in _AUTH_CONFIGS and _has_auth_entry(text):
        return "secret_file", ()
    _, _, rules = redact(text)
    return None, tuple(rules)


def plan(paths: Iterable[str], contents: Mapping[str, bytes], options: Options) -> Plan:
    """Decide for every path of a commit whether it is exported.

    ``contents`` holds the bytes of the paths that pass the path rules; a path without content
    (an unreadable blob) is left out.
    """
    result = Plan()
    for path in sorted(paths):
        reason = exclusion(path, options)
        if reason is None and path not in contents:
            reason = "unreadable"
        if reason is None:
            reason, rules = scan(path, contents[path])
            if rules:
                result.findings.append(Finding(path, rules))
                continue
        if reason is not None:
            result.excluded[path] = reason
        else:
            result.included.append(path)
    return result


def security_report(plan_: Plan, *, commit: str, version_no: int) -> str:
    """``SECURITY_REPORT.md``: what was scanned and what was left out (SC-44 point 4)."""
    by_reason: dict[str, int] = {}
    for reason in plan_.excluded.values():
        by_reason[reason] = by_reason.get(reason, 0) + 1
    lines = [
        "# Security report",
        "",
        f"Export of checkpoint v{version_no} (commit `{commit}`).",
        "",
        "## Secret scan",
        "",
        f"- Files scanned and exported: {len(plan_.included)}",
        "- Scanner: AI Factory credential rules (private keys, cloud and provider keys, tokens, "
        "credentials in URLs, credential assignments)",
        "- Findings: 0 (an export with findings is not produced)",
        "",
        "## Files left out",
        "",
    ]
    if not by_reason:
        lines.append("None.")
    for reason in sorted(by_reason):
        lines.append(f"- {reason.replace('_', ' ')}: {by_reason[reason]}")
    lines += [
        "",
        "Secret-bearing files (`.env`, private keys, key stores), dependency and build outputs, "
        "logs and the platform's internal state are never exported.",
        "",
    ]
    return "\n".join(lines)
