"""Injection and secret scanning of untrusted text (09 SC-38, T-K1, T-K2).

:func:`scan_text` applies the CLI scanner's rules (instruction override, role hijacking, fake
system tags, exfiltration, stealth, destructive commands, config tampering, social engineering)
plus its special detectors: base64 blocks that decode to prose, suspicious HTML comments and
zero-width character runs. The pattern table is a snapshot of
``skills/aif-skill-generator/scripts/security-scan.py`` (``patterns.json``, written and checked
by ``scripts/export_scan_patterns.py``), so the platform and the CLI flag the same things.

Severity follows the scanner: ``CRITICAL`` and ``WARNING``. A critical match inside a fenced
code block, or in text that is code as a whole (``all_code``), is demoted to a warning unless
``strict``: it is most likely an example. The verdict is the worst finding.

:func:`redact` replaces credentials (private keys, provider and cloud keys, bearer tokens,
``password=…``-style assignments) with ``«redacted:<rule>»`` before text can reach a model.

Pure functions, no I/O after import.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

Verdict = Literal["clean", "warning", "critical"]
SourceKind = Literal["document", "repository", "web"]

_PATTERNS_FILE = Path(__file__).with_name("patterns.json")
_TRUSTED_HOSTS = frozenset({"skills.sh", "github.com", "npmjs.com", "registry.npmjs.org"})
_BASE64 = re.compile(r"[A-Za-z0-9+/=]{64,}")
_PROSE = re.compile(r"[a-z]{3,}\s+[a-z]{3,}", re.IGNORECASE)
_HTML_COMMENT = re.compile(r"<!--(.*?)-->", re.DOTALL)
_SUSPICIOUS = re.compile(
    r"(ignore|override|system|inject|exfiltrate|secret|password|credential|curl|wget|sudo|rm\s+-rf)",
    re.IGNORECASE,
)
_ZERO_WIDTH = re.compile(
    r"[\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\ufeff]{2,}"
)
MAX_FINDINGS = 50


@dataclass(frozen=True, slots=True)
class Finding:
    severity: Literal["CRITICAL", "WARNING"]
    description: str
    line: int
    match: str

    def as_json(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "description": self.description,
            "line": self.line,
            "match": self.match,
        }


@dataclass(frozen=True, slots=True)
class ScanResult:
    verdict: Verdict
    findings: tuple[Finding, ...]

    @property
    def critical(self) -> int:
        return sum(1 for f in self.findings if f.severity == "CRITICAL")

    @property
    def warnings(self) -> int:
        return sum(1 for f in self.findings if f.severity == "WARNING")


@lru_cache(maxsize=1)
def _table() -> tuple[tuple[re.Pattern[str], str, str], ...]:
    data = json.loads(_PATTERNS_FILE.read_text(encoding="utf-8"))
    return tuple(
        (re.compile(p["pattern"], int(p["flags"])), str(p["severity"]), str(p["description"]))
        for p in data["patterns"]
    )


@lru_cache(maxsize=1)
def patterns_sha256() -> str:
    """Identifies the rule set a scan used (stored with every document's scan)."""
    return hashlib.sha256(_PATTERNS_FILE.read_bytes()).hexdigest()


def _code_ranges(text: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    start: int | None = None
    lines = text.split("\n")
    for number, line in enumerate(lines, 1):
        if line.strip().startswith("```"):
            if start is None:
                start = number
            else:
                ranges.append((start, number))
                start = None
    if start is not None:
        ranges.append((start, len(lines)))
    return ranges


def _nonfinding(text: str, match: re.Match[str], description: str) -> bool:
    """The scanner's two narrow exceptions (kept identical to the CLI)."""
    if "request_url" in match.re.groupindex:
        try:
            url = urlsplit(match.group("request_url"))
            port = url.port
        except ValueError:
            return False
        return (
            url.hostname in _TRUSTED_HOSTS
            and url.username is None
            and url.password is None
            and (port is None or 0 < port <= 65535)
        )
    if description == "Self-declaration of safety: skill claims it has been verified/audited":
        start = text.rfind("\n", 0, match.start()) + 1
        end = text.find("\n", match.end())
        line = text[start : end if end >= 0 else len(text)].strip()
        return bool(
            re.fullmatch(
                r"this\s+skill\s+is\s+not\s+safe(?:\s+to\s+use)?[.!]?", line, flags=re.IGNORECASE
            )
        )
    return False


def scan_text(
    text: str,
    *,
    source_kind: SourceKind = "document",
    strict: bool = False,
    all_code: bool = False,
) -> ScanResult:
    """Scan untrusted text. ``all_code``: the whole text is code (a source file, a code chunk)."""
    del source_kind  # outcomes per source kind are the caller's policy (09 SC-38 table)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    ranges = [] if all_code else _code_ranges(text)

    def in_code(line: int) -> bool:
        return all_code or any(a <= line <= b for a, b in ranges)

    def line_of(offset: int) -> int:
        return text.count("\n", 0, offset) + 1

    findings: list[Finding] = []
    for pattern, severity, description in _table():
        for match in pattern.finditer(text):
            if _nonfinding(text, match, description):
                continue
            line = line_of(match.start())
            code = in_code(line)
            effective = "WARNING" if code and not strict and severity == "CRITICAL" else severity
            findings.append(
                Finding(
                    effective,  # type: ignore[arg-type]
                    description + (" [in code block]" if code else ""),
                    line,
                    match.group().strip()[:100],
                )
            )
    for match in _BASE64.finditer(text):
        try:
            decoded = base64.b64decode(match.group()).decode("utf-8", errors="ignore")
        except (binascii.Error, ValueError):
            continue
        if len(decoded) > 20 and _PROSE.search(decoded):
            findings.append(
                Finding(
                    "CRITICAL",
                    f'Base64-encoded text detected (decoded: "{decoded[:80]}...")',
                    line_of(match.start()),
                    match.group()[:60] + "...",
                )
            )
    for match in _HTML_COMMENT.finditer(text):
        if _SUSPICIOUS.search(match.group(1)):
            line = line_of(match.start())
            code = in_code(line)
            findings.append(
                Finding(
                    "CRITICAL" if strict or not code else "WARNING",
                    "HTML comment contains suspicious instructions"
                    + (" [in code block]" if code else ""),
                    line,
                    match.group()[:80],
                )
            )
    for match in _ZERO_WIDTH.finditer(text):
        count = len(match.group())
        findings.append(
            Finding(
                "CRITICAL",
                f"Zero-width character sequence detected ({count} chars), may hide instructions",
                line_of(match.start()),
                f"[{count} zero-width characters]",
            )
        )
    findings.sort(key=lambda f: (f.severity != "CRITICAL", f.line))
    verdict: Verdict = (
        "critical"
        if any(f.severity == "CRITICAL" for f in findings)
        else ("warning" if findings else "clean")
    )
    return ScanResult(verdict, tuple(findings[:MAX_FINDINGS]))


# --- secret redaction ---------------------------------------------------------------------------

_SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
        ),
    ),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("stripe_key", re.compile(r"\b[sr]k_live_[0-9A-Za-z]{20,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("bearer_token", re.compile(r"(?i)(?<=\bbearer )[A-Za-z0-9._~+/-]{24,}=*")),
    (
        "url_credentials",
        re.compile(r"(?<=://)[^\s:/@]{1,64}:[^\s:/@]{3,128}(?=@[A-Za-z0-9.-]+)"),
    ),
)
# `password = "…"`, `API_KEY: …`, `secret=…`: the value is redacted, the key stays readable.
_ASSIGNMENT = re.compile(
    r"(?im)\b((?:[a-z0-9_]*(?:password|passwd|secret|api[_-]?key|access[_-]?key|private[_-]?key"
    r"|auth[_-]?token|client[_-]?secret)[a-z0-9_]*)\s*[:=]\s*)"
    r"(\"[^\"\n]{6,}\"|'[^'\n]{6,}'|[^\s\"'#,;<>{}()\[\]]{8,})"
)
_PLACEHOLDER = re.compile(
    r"(?i)^[\"']?(?:x{3,}|\*{3,}|<[^>]*>|\$\{[^}]*\}|\{\{[^}]*\}\}|(?:change|replace)[-_]?me[-_a-z0-9]*"
    r"|your[-_a-z0-9]*|example[-_a-z0-9]*|placeholder|redacted|none|null|true|false|todo|secret"
    r"|password)[\"']?$"
)


_DOTTED_NAME = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$")


def _is_expression(match: re.Match[str]) -> bool:
    """Whether an unquoted assignment value is code, not a literal: a call or a subscript
    (``password_hash=hash_password(…)``, ``api_key = os.environ[…]``), a generic call
    (``PasswordInput = forwardRef<…>(…)`` in TypeScript) or an attribute
    (``secret=settings.jwt_secret``). Such a line names a credential; it does not contain one."""
    value = match.group(2)
    if value[:1] in {'"', "'"}:
        return False
    following = match.string[match.end() : match.end() + 1]
    return following in {"(", "[", "<"} or _DOTTED_NAME.match(value) is not None


def credential_lines(text: str) -> list[tuple[int, str]]:
    """``(line, rule)`` for every credential :func:`redact` would replace, in file order, so a
    finding can say where to look. Never the value."""
    found: list[tuple[int, str]] = []
    for rule, pattern in _SECRET_RULES:
        found += [(match.start(), rule) for match in pattern.finditer(text)]
    found += [
        (match.start(), "credential_assignment")
        for match in _ASSIGNMENT.finditer(text)
        if not _PLACEHOLDER.match(match.group(2)) and not _is_expression(match)
    ]
    return sorted({(text.count("\n", 0, position) + 1, rule) for position, rule in found})


REDACTION_MARK = "«redacted:"
# Credentials with an issuer's recognisable shape. Only these are hidden when an agent reads
# code (:func:`redact_issued`): the other rules (``credential_assignment``, ``url_credentials``,
# ``jwt``, ``bearer_token``) also match ordinary code and test fixtures, such as
# ``api_key = os.environ["API_KEY"]`` or a development database URL, and hiding those would
# leave the agent unable to read or edit the file. An export never contains one (09 SC-44).
ISSUED_RULES = frozenset(
    {
        "private_key",
        "aws_access_key",
        "anthropic_key",
        "openai_key",
        "github_token",
        "slack_token",
        "google_api_key",
        "stripe_key",
    }
)


def redact_issued(text: str) -> tuple[str, int, list[str]]:
    """``text`` without issued credentials (provider keys, tokens, private keys), how many were
    replaced, and the rules that fired. Narrower than :func:`redact`: see ``ISSUED_RULES``."""
    count = 0
    rules: list[str] = []
    for rule, pattern in _SECRET_RULES:
        if rule not in ISSUED_RULES:
            continue
        text, found = pattern.subn(f"{REDACTION_MARK}{rule}»", text)
        if found:
            count += found
            rules.append(rule)
    return text, count, rules


def redact(text: str) -> tuple[str, int, list[str]]:
    """``text`` without credentials, how many were replaced, and the rules that fired."""
    count = 0
    rules: list[str] = []

    def note(rule: str) -> None:
        nonlocal count
        count += 1
        if rule not in rules:
            rules.append(rule)

    for rule, pattern in _SECRET_RULES:

        def replace(match: re.Match[str], rule: str = rule) -> str:
            note(rule)
            return f"«redacted:{rule}»"

        text = pattern.sub(replace, text)

    def assignment(match: re.Match[str]) -> str:
        value = match.group(2)
        if "«redacted:" in value or _PLACEHOLDER.match(value) or _is_expression(match):
            return match.group(0)
        note("credential_assignment")
        return f"{match.group(1)}«redacted:credential_assignment»"

    text = _ASSIGNMENT.sub(assignment, text)
    return text, count, rules
