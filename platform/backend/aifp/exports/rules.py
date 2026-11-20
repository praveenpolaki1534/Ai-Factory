"""What an export may contain (09 SC-44). Pure functions over paths and file contents.

1. **Exclusions**, always applied: secret-bearing files, dependency and build outputs, logs,
   and everything under ``.ai-factory/`` except the CLI-compatible context files (14 §10).
2. **Secret scan** of the files that remain, with the platform's credential rules (the same ones
   that redact documents on ingest, SC-38). A finding names the path, the lines and the rules,
   never the value.
3. **Verdict** (SC-44 point 3): an issued credential (a private key, a provider's key or token)
   blocks the export with no override. Any other finding (a password assigned in code, a user and
   password in a URL, a token-shaped string) blocks it until a maintainer overrides it with a
   justification: such rules also match development defaults, examples and test data. An
   override names the file by the SHA-256 of its content, so it holds for that content only.

gitleaks and the hashes of the organization's own credentials arrive with the full pipeline in P9.
"""

from __future__ import annotations

import fnmatch
import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath

from aifp.security.injection_scan import ISSUED_RULES, credential_lines

# A text file larger than this is not scanned and therefore not exported.
MAX_SCANNED_BYTES = 2 * 1024 * 1024
MAX_REPORTED = 200
# The lines of one finding a summary lists; the count says how many there are.
MAX_LINES = 50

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
# What a walker of a working copy skips without looking inside (dependencies, builds, caches).
OUTPUT_DIRS = _OUTPUT_DIRS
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
    # The ``delivery/`` folder: the phase demo and the readiness report (aifp.exports.delivery).
    include_delivery: bool = True


@dataclass(frozen=True, slots=True)
class Finding:
    path: str
    rules: tuple[str, ...]
    # ``(line, rule)`` of every match, so a person can check each one; never the value.
    lines: tuple[tuple[int, str], ...] = ()
    # The SHA-256 of the file's content: what an override names.
    sha256: str = ""

    @property
    def hard(self) -> bool:
        """An issued credential (a private key, a provider's key or token): never exported."""
        return any(rule in ISSUED_RULES for rule in self.rules)

    @property
    def test(self) -> bool:
        """In a test suite, where credentials are usually fixtures."""
        return is_test(self.path)


@dataclass(frozen=True, slots=True)
class Override:
    """A maintainer's override of the findings of a blocked export (09 SC-44 point 3)."""

    justification: str
    at: datetime
    # path -> the SHA-256 of the content the maintainer reviewed
    files: Mapping[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Plan:
    """The files an export contains and why the others were left out."""

    included: list[str] = field(default_factory=list)
    excluded: dict[str, str] = field(default_factory=dict)  # path -> reason
    # What blocks the export: every finding no override covers.
    findings: list[Finding] = field(default_factory=list)
    # Findings a maintainer overrode: their files are exported.
    overridden: list[Finding] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return bool(self.findings)

    @property
    def hard_block(self) -> bool:
        """Whether an issued credential blocks the export: no override can lift that."""
        return any(f.hard for f in self.findings)


_DOC_DIRS = frozenset({"docs", "doc", "documentation"})
_DOC_SUFFIXES = (".md", ".mdx", ".rst", ".adoc")
_DOC_NAMES = ("readme*", "changelog*", "license*", "licence*", "contributing*", "notice*")
_CONTRACT_NAMES = (
    "openapi.json", "openapi.yaml", "openapi.yml", "swagger.json", "swagger.yaml",
    "*.openapi.json", "*.openapi.yaml", "*.openapi.yml",
)  # fmt: skip


def is_doc(path: str) -> bool:
    """Whether ``path`` is documentation (``docs_zip``, FR-DEL-03): a README, changelog or
    licence, a Markdown/reStructuredText/AsciiDoc file, anything in a ``docs`` directory, an
    API contract, or the ``.ai-factory/`` context (which the path rules then decide on)."""
    parts = PurePosixPath(path).parts
    lower = parts[-1].lower() if parts else ""
    return (
        (bool(parts) and parts[0] == ".ai-factory")
        or any(d.lower() in _DOC_DIRS for d in parts[:-1])
        or lower.endswith(_DOC_SUFFIXES)
        or any(fnmatch.fnmatchcase(lower, pattern) for pattern in (*_DOC_NAMES, *_CONTRACT_NAMES))
    )


def is_test(path: str) -> bool:
    parts = PurePosixPath(path).parts
    lower = parts[-1].lower() if parts else ""
    return any(d in _TEST_DIRS for d in parts[:-1]) or any(
        fnmatch.fnmatchcase(lower, pattern) for pattern in _TEST_NAMES
    )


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
    if not options.include_tests and is_test(path):
        return "tests_not_requested"
    return None


def _has_auth_entry(text: str) -> bool:
    lowered = text.lower()
    return any(
        marker in lowered for marker in ("_authtoken", "_auth=", "password", "cleartextpassword")
    )


def _scan(path: str, content: bytes) -> tuple[str | None, tuple[tuple[int, str], ...]]:
    """``(exclusion reason, (line, rule) of every credential)`` for a file that passed the path
    rules."""
    if b"\0" in content[:8192]:
        return None, ()  # binary: nothing to scan with text rules
    if len(content) > MAX_SCANNED_BYTES:
        return "too_large_to_scan", ()
    text = content.decode("utf-8", "replace")
    if PurePosixPath(path).name.lower() in _AUTH_CONFIGS and _has_auth_entry(text):
        return "secret_file", ()
    return None, tuple(credential_lines(text))


def _rules(lines: Iterable[tuple[int, str]]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(rule for _, rule in lines))


def scan(path: str, content: bytes) -> tuple[str | None, tuple[str, ...]]:
    """``(exclusion reason, rules that fired)`` for a file that passed the path rules."""
    reason, lines = _scan(path, content)
    return reason, _rules(lines)


def plan(
    paths: Iterable[str],
    contents: Mapping[str, bytes],
    options: Options,
    overrides: Mapping[str, str] | None = None,
) -> Plan:
    """Decide for every path of a commit whether it is exported.

    ``contents`` holds the bytes of the paths that pass the path rules; a path without content
    (an unreadable blob) is left out. ``overrides`` maps a path to the SHA-256 of the content a
    maintainer overrode: a file whose findings are all overridable is exported when its content
    still has that hash.
    """
    result = Plan()
    for path in sorted(paths):
        reason = exclusion(path, options)
        if reason is None and path not in contents:
            reason = "unreadable"
        if reason is None:
            content = contents[path]
            reason, lines = _scan(path, content)
            if lines:
                digest = hashlib.sha256(content).hexdigest()
                finding = Finding(path, _rules(lines), lines, digest)
                if not finding.hard and (overrides or {}).get(path) == digest:
                    result.overridden.append(finding)
                    result.included.append(path)
                else:
                    result.findings.append(finding)
                continue
        if reason is not None:
            result.excluded[path] = reason
        else:
            result.included.append(path)
    return result


def describe(finding: Finding) -> dict[str, object]:
    """A finding as an export summary keeps it: paths, lines and rules, never a value."""
    return {
        "path": finding.path,
        "rules": list(finding.rules),
        "lines": [list(entry) for entry in finding.lines[:MAX_LINES]],
        "count": len(finding.lines),
        "sha256": finding.sha256,
        "hard": finding.hard,
        "test": finding.test,
    }


def security_report(
    plan_: Plan, *, commit: str, version_no: int, override: Override | None = None
) -> str:
    """``SECURITY_REPORT.md``: what was scanned and what was left out or overridden (SC-44
    point 4)."""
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
        "- Findings that block an export: 0 (an export with one is not produced)",
        f"- Findings a maintainer reviewed and overrode: {len(plan_.overridden)}",
        "",
    ]
    if plan_.overridden:
        reason = " ".join((override.justification if override else "").split())
        when = override.at.strftime("%Y-%m-%d %H:%M UTC") if override else "before this export"
        lines += [
            "## Overridden findings",
            "",
            f"A maintainer reviewed these on {when} and overrode them (09 SC-44), saying:",
            "",
            f"> {reason or '(no justification recorded)'}",
            "",
            "Each override holds for the file's content (its SHA-256) at this checkpoint only. "
            "Issued credentials (private keys, provider keys and tokens) can never be overridden.",
            "",
        ]
        for finding in plan_.overridden:
            where = ", ".join(f"line {line} ({rule})" for line, rule in finding.lines[:MAX_LINES])
            more = len(finding.lines) - MAX_LINES
            tail = f", and {more} more" if more > 0 else ""
            lines.append(f"- `{finding.path}` (sha256 `{finding.sha256[:12]}`): {where}{tail}")
        lines.append("")
    lines += ["## Files left out", ""]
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
