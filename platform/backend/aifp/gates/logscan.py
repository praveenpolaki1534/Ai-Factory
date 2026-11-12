"""Error lines in a server's output (08 §B2 ``runtime``: "log patterns").

A server that answers its health check can still be broken: an unhandled exception in a startup
hook or a background task only shows in its log. These patterns are deliberately few and
anchored, so ordinary text that mentions an error ("0 errors", a route called ``/errors``) does
not fail a gate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_FINDINGS = 10
# A level at the start of the line, after an optional "[tag]" or "date time" prefix, followed by
# a separator: "ERROR: x", "ERROR:root:x" (Python's default), "[ERROR] x", "... CRITICAL - x".
_LEVEL = re.compile(r"^\s*(?:\[[^\]]*\]\s*|\S+\s+\S+\s+)?\[?(ERROR|CRITICAL|FATAL)\b[\]:\s|-]")
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("traceback", re.compile(r"Traceback \(most recent call last\)")),
    ("asgi_exception", re.compile(r"Exception in ASGI application")),
    ("unhandled_rejection", re.compile(r"Unhandled(?:Promise)?Rejection|Uncaught Exception", re.I)),
    ("panic", re.compile(r"^(?:panic:|fatal error:)", re.I)),
    ("crash", re.compile(r"Segmentation fault|core dumped", re.I)),
    ("error_level", _LEVEL),
)


@dataclass(frozen=True, slots=True)
class LogFinding:
    rule: str
    line: int
    text: str


def error_lines(output: str) -> list[LogFinding]:
    """The lines of ``output`` that report a failure, at most ``MAX_FINDINGS``."""
    findings: list[LogFinding] = []
    for number, raw in enumerate(output.splitlines(), start=1):
        line = raw.rstrip()
        for rule, pattern in _PATTERNS:
            if pattern.search(line):
                findings.append(LogFinding(rule, number, line.strip()[:300]))
                break
        if len(findings) >= MAX_FINDINGS:
            break
    return findings
