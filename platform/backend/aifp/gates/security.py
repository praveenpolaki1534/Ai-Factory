"""The ``security`` gate, basic (08 §B2, 04 §11.6): committed secrets, unsafe code patterns and
vulnerable dependencies.

1. **Secret scan** of the commit's tracked files with the platform's credential rules (the ones
   that redact documents and block exports, 09 SC-38/SC-44). A hit, or a secret-bearing file such
   as ``.env`` or a private key in the repository, blocks. Findings name the path and the rule,
   never the value.
2. **Code checks** (:func:`scan_code`), the production standards' patterns a reader can be sure
   of (platform/playbooks/standards): HTML set from data with no sanitizer in the file (stored
   XSS) blocks; migrations in a container's start command, a single-process Python server and
   FastAPI ``BackgroundTasks`` are warnings.
3. **Dependency audit** with the stack's own tool (``pip-audit``, ``npm audit``), where the
   sandbox can reach the advisory database. ``critical`` and ``high`` block; lower severities and
   advisories without a severity are warnings. When the audit cannot run, the gate says so and is
   at most ``warn``: it never reports dependencies as checked when they were not.

4. **Pinned scanners** (G-21), optional: Semgrep with the platform's own local rules and
   gitleaks, in their own sandbox image without network (:mod:`aifp.gates.scanners`). Their
   high-confidence findings block as code findings; when the image is not there they are
   recorded as not run.

The ``security`` role's own findings join in the full gate (P8).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from aifp.exports import rules
from aifp.security.injection_scan import ISSUED_RULES, credential_lines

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


# What a repository must never hold: a key in its issuer's shape, a secret-bearing file, a
# registry token. The other rules (``credential_assignment``, ``url_credentials``, ``jwt``,
# ``bearer_token``) also match ordinary code, so what they find is a warning to read.
HARD_RULES = ISSUED_RULES | {"secret_file", "registry_credentials"}
_EXAMPLE_NAMES = frozenset({".env.example", ".env.sample", ".env.template", ".env.dist"})
# Stylesheets, markup and prose name passwords without holding one.
_PROSE_FILES = frozenset({".css", ".scss", ".less", ".md", ".mdx", ".html", ".svg", ".txt"})
_QUOTED = re.compile(r"""[:=]\s*(["'`])(.*?)\1""")


def _sentence(text: str, line: int) -> bool:
    """The assignment on ``line`` holds a sentence (a message that mentions a password), not a
    value: a credential has no spaces."""
    lines = text.splitlines()
    if not 0 < line <= len(lines):
        return False
    match = _QUOTED.search(lines[line - 1])
    return match is not None and " " in match.group(2).strip()


def split_secrets(
    found: list[dict[str, Any]], files: Mapping[str, bytes]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(blockers, warnings)`` of :func:`scan_files`' findings. A finding with a hard rule
    blocks. Of the rest, a placeholder in an example settings file, a fixture in a test, and a
    message or a comment that only mentions a password are expected and dropped; a password-like
    value in application code is a warning."""
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for finding in found:
        if HARD_RULES.intersection(finding.get("rules", [])):
            blockers.append(finding)
            continue
        path = PurePosixPath(finding["file"])
        if (
            rules.is_test(finding["file"])
            or path.name.lower() in _EXAMPLE_NAMES
            or path.suffix.lower() in _PROSE_FILES
        ):
            continue
        text = files.get(finding["file"], b"").decode("utf-8", "replace")
        places = credential_lines(text)
        if places and all(
            rule == "credential_assignment" and _sentence(text, line) for line, rule in places
        ):
            continue
        warnings.append({**finding, "severity": "warning"})
    return blockers, warnings


# HTML set from data: React's prop, Vue's directive, and the DOM's own sinks (an empty string
# literal only clears an element).
_HTML_SINK = re.compile(
    r"dangerouslySetInnerHTML\s*=\s*\{|\bv-html\s*=|\.(?:inner|outer)HTML\s*\+?=\s*(?!\s*(['\"`])\1)"
    r"|\binsertAdjacentHTML\s*\(|\bdocument\.write(?:ln)?\s*\("
)
_SANITIZED = re.compile(r"DOMPurify|sanitize|SafeHtml", re.IGNORECASE)
_MARKUP_FILES = frozenset({".js", ".jsx", ".ts", ".tsx", ".mjs", ".vue", ".svelte", ".html"})
# A start command that also migrates: several replicas race each other at every start.
_MIGRATE_AT_START = re.compile(
    r"^\s*(?:CMD|ENTRYPOINT)\b.*(?:alembic\s+upgrade|manage\.py\s+migrate|prisma\s+migrate\s+deploy"
    r"|artisan\s+migrate|database\s+update)",
    re.IGNORECASE | re.MULTILINE,
)
_START = re.compile(r"^\s*(?:CMD|ENTRYPOINT)\b.*$", re.IGNORECASE | re.MULTILINE)
_SEVERAL_PROCESSES = re.compile(r"gunicorn|--workers|WEB_CONCURRENCY", re.IGNORECASE)
# Used, not mentioned: imported from FastAPI or Starlette, or a parameter typed with it.
_BACKGROUND_TASKS = re.compile(
    r"^\s*from\s+(?:fastapi|starlette)[\w.]*\s+import\b[^\n]*\bBackgroundTasks\b"
    r"|:\s*BackgroundTasks\b",
    re.MULTILINE,
)


def _line_of(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def scan_code(files: Mapping[str, bytes]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(blockers, warnings)``: the production standards' patterns a reader can be sure of."""
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for path in sorted(files):
        if rules.exclusion(path, _NOTHING) is not None or rules.is_test(path):
            continue
        name = PurePosixPath(path).name
        suffix = PurePosixPath(path).suffix.lower()
        is_dockerfile = name.lower().startswith("dockerfile")
        if suffix not in _MARKUP_FILES and suffix != ".py" and not is_dockerfile:
            continue
        text = files[path].decode("utf-8", "replace")
        if suffix in _MARKUP_FILES and not _SANITIZED.search(text):
            sink = _HTML_SINK.search(text)
            if sink is not None:
                blockers.append(
                    {
                        "severity": "error",
                        "source": "code_check",
                        "file": path,
                        "line": _line_of(text, sink.start()),
                        "summary": f"{path} sets HTML from data without a sanitizer: a script "
                        "stored in that data runs in every reader's browser (stored XSS). Show "
                        "rich text with the SafeHtml component (DOMPurify), or as plain text",
                        "rules": ["html_without_sanitizer"],
                    }
                )
        if is_dockerfile:
            if (found := _MIGRATE_AT_START.search(text)) is not None:
                warnings.append(
                    {
                        "severity": "warning",
                        "source": "code_check",
                        "file": path,
                        "line": _line_of(text, found.start()),
                        "summary": "The container migrates the database at every start: replicas "
                        "race each other. Run migrations as a release step (a one-off job)",
                        "rules": ["migrations_at_start"],
                    }
                )
            single = next(
                (
                    start
                    for start in _START.finditer(text)
                    if re.search(r"\buvicorn\b", start.group(0))
                    and not _SEVERAL_PROCESSES.search(start.group(0))
                ),
                None,
            )
            if single is not None:
                warnings.append(
                    {
                        "severity": "warning",
                        "source": "code_check",
                        "file": path,
                        "line": _line_of(text, single.start()),
                        "summary": "The API runs as one process: run several workers (gunicorn "
                        "with uvicorn workers, or uvicorn --workers)",
                        "rules": ["single_process_server"],
                    }
                )
        if suffix == ".py" and (found := _BACKGROUND_TASKS.search(text)) is not None:
            warnings.append(
                {
                    "severity": "warning",
                    "source": "code_check",
                    "file": path,
                    "line": _line_of(text, found.start()),
                    "summary": "FastAPI BackgroundTasks run in the web process and are lost on "
                    "a restart: slow or external work (AI, email, files) belongs in a job queue",
                    "rules": ["background_tasks"],
                }
            )
    return blockers[:MAX_BLOCKERS], warnings[:MAX_BLOCKERS]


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
