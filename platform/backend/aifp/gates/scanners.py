"""Pinned scanners for generated code (G-21): Semgrep and gitleaks as optional parts of the
``security`` gate.

Both run in their own sandbox image (``platform/sandbox-images/scanners``: pinned versions, the
rules inside the image, no network at run time) on the commit's work directory, through the
image's wrappers ``aifp-semgrep`` and ``aifp-gitleaks``, which print the tool's JSON report. This
module holds what the gate needs around that: which commands to run (:data:`SCANNERS`), and the
parsers that turn a report into the gate's blockers and warnings (:class:`aifp.gates.security.
Audit`, the shape the dependency audit uses).

**What blocks.** A scanner finding is a finding in the code, so it blocks like the gate's own
secret scan and code checks, and unlike a dependency advisory it is never softened
(``source`` is :data:`SOURCE`, not ``dependency_audit``). Only high-confidence findings block:

- Semgrep: a rule of ``ERROR`` severity whose metadata says ``confidence: HIGH`` (the bundled
  rules mark the patterns that are wrong wherever they appear). Everything else warns.
- gitleaks: a rule that names an issuer's key shape (an AWS key, a GitHub token, a private key).
  ``generic-api-key`` and the other entropy rules (:data:`GITLEAKS_GENERIC`) warn: they also
  match hashes, identifiers and test data.
- A finding in a test, a fixture or an example settings file warns, whatever its rule.

Findings name the file, the line and the rule. A gitleaks report can carry the matched text
(``Secret``, ``Match``); it is never copied, whether the tool redacted it or not.

When the scanners cannot run (no image configured, the sandbox host does not have it, the
command was killed, the report is unreadable) the gate records each as not run with the reason
and never reports the code as scanned (:func:`not_run`).
"""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import Any

from aifp.exports import rules
from aifp.gates.security import Audit

SOURCE = "scanner"
MAX_FINDINGS = 50
SEMGREP = "semgrep"
GITLEAKS = "gitleaks"
# tool -> the image's wrapper, which runs the pinned tool with the bundled rules on the work
# directory and prints its JSON report to stdout (platform/sandbox-images/scanners).
SCANNERS: dict[str, list[str]] = {
    SEMGREP: ["aifp-semgrep"],
    GITLEAKS: ["aifp-gitleaks"],
}
# gitleaks rules that fire on entropy or on a generic `key = value` shape, not on an issuer's
# key format: read by a person, never a blocker.
GITLEAKS_GENERIC = frozenset(
    {"generic-api-key", "curl-auth-header", "curl-auth-user", "jwt", "jwt-base64"}
)
_EXAMPLE_NAMES = frozenset({".env.example", ".env.sample", ".env.template", ".env.dist"})


def not_run(tool: str, reason: str) -> Audit:
    return Audit(tool, ran=False, reason=reason)


def _expected(path: str) -> bool:
    """A path where a risky pattern or a key-shaped value is expected and not shipped: tests,
    fixtures and example settings."""
    return rules.is_test(path) or PurePosixPath(path).name.lower() in _EXAMPLE_NAMES


def _document(output: str, opening: str, closing: str) -> Any:
    """The JSON document in a tool's output (wrappers and tools may print notices around it)."""
    start = output.find(opening)
    end = output.rfind(closing)
    if start < 0 or end < start:
        return None
    try:
        return json.loads(output[start : end + 1])
    except ValueError:
        return None


def _path(value: Any) -> str:
    return str(value or "").replace("\\", "/").removeprefix("./").removeprefix("/workspace/")


def _finish(tool: str, blockers: list[dict[str, Any]], warnings: list[dict[str, Any]]) -> Audit:
    order = lambda f: (f["file"], f.get("line") or 0, f["rules"][0])  # noqa: E731
    return Audit(
        tool,
        ran=True,
        blockers=sorted(blockers, key=order)[:MAX_FINDINGS],
        warnings=sorted(warnings, key=order)[:MAX_FINDINGS],
    )


def parse_semgrep(output: str) -> Audit:
    """``semgrep scan --json``: ``{"results": [{"check_id", "path", "start": {"line"}, "extra":
    {"message", "severity", "metadata": {"confidence"}}}], "errors": [...]}``. A report without
    ``results`` is no report: the scan did not run."""
    document = _document(output, "{", "}")
    results = document.get("results") if isinstance(document, dict) else None
    if not isinstance(results, list):
        return not_run(SEMGREP, "semgrep produced no report")
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for result in results:
        if not isinstance(result, dict):
            continue
        extra = result.get("extra") if isinstance(result.get("extra"), dict) else {}
        metadata = extra.get("metadata") if isinstance(extra.get("metadata"), dict) else {}
        path = _path(result.get("path"))
        start = result.get("start") if isinstance(result.get("start"), dict) else {}
        line = start.get("line") if isinstance(start.get("line"), int) else None
        # The rule's own name: semgrep prefixes it with the directory the rules were read from.
        rule = str(result.get("check_id") or "semgrep").rsplit(".", 1)[-1]
        severity = str(extra.get("severity") or "").upper()
        confidence = str(metadata.get("confidence") or "").upper()
        blocking = severity == "ERROR" and confidence == "HIGH" and not _expected(path)
        message = " ".join(str(extra.get("message") or rule).split())[:300]
        finding: dict[str, Any] = {
            "severity": "error" if blocking else "warning",
            "source": SOURCE,
            "tool": SEMGREP,
            "file": path,
            "line": line,
            "summary": f"{path}{f':{line}' if line else ''}: {message}",
            "rules": [rule],
        }
        if confidence:
            finding["confidence"] = confidence.lower()
        (blockers if blocking else warnings).append(finding)
    return _finish(SEMGREP, blockers, warnings)


def parse_gitleaks(output: str) -> Audit:
    """``gitleaks detect --report-format json``: a list of ``{"RuleID", "Description", "File",
    "StartLine", "Secret", "Match", ...}``; ``[]`` when nothing was found. The matched text is
    never read."""
    document = _document(output, "[", "]")
    if not isinstance(document, list):
        return not_run(GITLEAKS, "gitleaks produced no report")
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None, str]] = set()
    for leak in document:
        if not isinstance(leak, dict):
            continue
        path = _path(leak.get("File"))
        line = leak.get("StartLine") if isinstance(leak.get("StartLine"), int) else None
        rule = str(leak.get("RuleID") or "gitleaks")
        if (path, line, rule) in seen:
            continue
        seen.add((path, line, rule))
        blocking = rule not in GITLEAKS_GENERIC and not _expected(path)
        what = " ".join(str(leak.get("Description") or rule).split())[:200]
        finding = {
            "severity": "error" if blocking else "warning",
            "source": SOURCE,
            "tool": GITLEAKS,
            "file": path,
            "line": line,
            "summary": f"{path}{f':{line}' if line else ''} holds what looks like a secret "
            f"({what}); remove it from the code and rotate it",
            "rules": [rule],
        }
        (blockers if blocking else warnings).append(finding)
    return _finish(GITLEAKS, blockers, warnings)


PARSERS = {SEMGREP: parse_semgrep, GITLEAKS: parse_gitleaks}
