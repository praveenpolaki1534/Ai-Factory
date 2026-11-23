"""The review gates: a reviewer's findings as a gate result v2 (04 §11.5, 08 §B2).

A reviewer (role ``code_review`` or ``security``, both read-only) reports
``role_payload.findings``. Code decides the verdict, never the model, in three steps that
each can only make a finding weigh less, never more than the reviewer said:

1. **Evidence** (:func:`with_evidence`). Every finding quotes the line it is about
   (``quote``). The platform looks for the quote in the file at the reviewed commit, at or
   near the stated line, ignoring whitespace. A finding at blocking level (an ``error`` that
   is high-confidence or validated) whose quote is missing or is not there is lowered to
   ``medium`` confidence and marked ``evidence: "unverified"``: it warns instead of blocking.
   A finding that was never checked does not block either (:attr:`Finding.blocking`), so the
   step cannot be skipped.
2. **A second opinion** (:mod:`aifp.gates.review_check`). One cheap model call sees each
   blocking finding's claim and the code around it, without the reviewer's reasoning or its
   suggested fix, and confirms or rejects it. A rejected finding becomes a warning with the
   reason; a confirmed one is ``validated``.
3. **The verdict** (:func:`outcome`). A finding blocks when it is an ``error``, its evidence is
   verified and it is high-confidence or validated; any other warning or error makes the gate
   ``warn``.

The code reviewer's verdict is the ``code_review`` gate; the security reviewer's is
``security_review`` (:data:`GATE_TYPES`), so the two are told apart where they are stored.
The fields the platform sets (``evidence``, ``check``, ``check_reason``) are optional in the
stored finding: results written before them, and the screens that read them, stay valid.

The designer's review of built screens (role ``uiux``, category ``design``: what it saw in
the browser and could not fix in its own paths) reports in the same shape and goes through
the same cycle. Its evidence is the screen, not a line of code, so its findings are checked
for naming a file of the reviewed commit (:func:`with_screen_evidence`) and get no second
opinion from a model that cannot see the screen.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
)

from aifp.gates.runner import GateOutcome

MAX_FINDINGS = 50
MAX_LISTED = 20

Severity = Literal["error", "warning", "info"]
Confidence = Literal["high", "medium", "low"]
Category = Literal[
    "correctness", "security", "performance", "maintainability", "architecture", "api_compat",
    "tests", "design",
]  # fmt: skip
Evidence = Literal["verified", "unverified"]
# The second opinion on a blocking finding (aifp.gates.review_check). ``not_checked``: the
# check could not run (no provider, the budget refused it, the call failed).
Check = Literal["confirmed", "rejected", "unsure", "not_checked"]

SUMMARY_MAX = 1000
FIX_MAX = 4000
QUOTE_MAX = 600
REASON_MAX = 300
# A quote shorter than this (without whitespace) is in every file: "}" proves nothing.
QUOTE_MIN = 8
# "At or near the stated line": reviewers count a line or two off, and the file may have moved
# a few lines between the reviewer's read and its report.
NEAR_LINES = 6

# reviewer role -> the gate its verdict is recorded as
GATE_TYPES: dict[str, str] = {"code_review": "code_review", "security": "security_review"}
# The gates whose results are reviewers' findings; the ``code_review`` checkpoint gate counts
# them all (GateRunner._reviews), so a failing security review still stops the checkpoint.
REVIEW_GATES: tuple[str, ...] = tuple(dict.fromkeys(GATE_TYPES.values()))

_SPACE = re.compile(r"\s+")


class Finding(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: Annotated[str, Field(min_length=1, max_length=40)]
    severity: Severity
    confidence: Confidence = "medium"
    category: Category = "correctness"
    file: Annotated[str, Field(min_length=1, max_length=1024)]
    line: Annotated[int, Field(ge=1)] | None = None
    summary: Annotated[str, Field(min_length=1, max_length=SUMMARY_MAX)]
    suggested_fix: Annotated[str, Field(max_length=FIX_MAX)] | None = None
    validated: bool = False
    # The exact line(s) the finding is about, copied from the file.
    quote: Annotated[str, Field(max_length=QUOTE_MAX)] | None = None
    # Set by the platform, never by the reviewer (parse drops what a report claims).
    evidence: Evidence | None = None
    check: Check | None = None
    check_reason: Annotated[str, Field(max_length=REASON_MAX)] | None = None

    @field_validator("summary", "suggested_fix", "quote", "check_reason", mode="before")
    @classmethod
    def _cut(cls, value: object, info: ValidationInfo) -> object:
        """A finding that says too much is cut, not refused: a refused report costs the whole
        review attempt, and the finding's first thousand characters carry its point."""
        limit = {"summary": SUMMARY_MAX, "quote": QUOTE_MAX, "check_reason": REASON_MAX}.get(
            info.field_name or "", FIX_MAX
        )
        if isinstance(value, str) and len(value) > limit:
            return value[: limit - 1].rstrip() + "…"
        return value

    @property
    def blocking_level(self) -> bool:
        """What the reviewer claims: an error it is sure of."""
        return self.severity == "error" and (self.confidence == "high" or self.validated)

    @property
    def blocking(self) -> bool:
        """The claim, and its quote found in the file: without the evidence step a finding
        never blocks."""
        return self.blocking_level and self.evidence == "verified"


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    findings: Annotated[list[Finding], Field(max_length=MAX_FINDINGS)]


class InvalidFindingsError(ValueError):
    """The report's ``role_payload`` does not follow the review contract."""


def parse(role_payload: dict[str, Any]) -> list[Finding]:
    """The findings of a review report. A review that found nothing says ``findings: []``; a
    report without the key is invalid, so a reviewer cannot pass by saying nothing. What the
    platform decides (``evidence``, ``check``) is dropped from the report: a reviewer cannot
    declare its own quote verified."""
    if "findings" not in role_payload:
        msg = "role_payload.findings is required (an empty list when nothing was found)"
        raise InvalidFindingsError(msg)
    try:
        findings = _Payload.model_validate(role_payload).findings
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        msg = f"role_payload.{where}: {first['msg']}"
        raise InvalidFindingsError(msg) from exc
    return [
        f.model_copy(update={"evidence": None, "check": None, "check_reason": None})
        for f in findings
    ]


def _normal(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def _quoted(quote: str) -> list[str]:
    """The quote's lines as the file would have them: no code fence or backticks around
    them, no blank lines, whitespace collapsed."""
    lines = []
    for raw in quote.replace("\r\n", "\n").split("\n"):
        line = _normal(raw)
        if line.startswith("```"):
            continue
        line = _normal(line.strip("`"))
        if line:
            lines.append(line)
    return lines


def locate(content: str, quote: str | None, line: int | None) -> int | None:
    """The 1-based line where ``quote`` starts in ``content``, or None when it is not there.

    Whitespace is ignored (indentation, line wrapping, a trailing newline). With a ``line``,
    the quote must start within :data:`NEAR_LINES` of it; without one, anywhere in the file. A
    quote too short to mean anything is never found."""
    if not quote:
        return None
    wanted = _quoted(quote)
    if len("".join(wanted).replace(" ", "")) < QUOTE_MIN:
        return None
    lines = [_normal(text) for text in content.replace("\r\n", "\n").split("\n")]
    first, target = wanted[0], " ".join(wanted)
    if line is None:
        candidates = range(len(lines))
    else:
        candidates = range(max(0, line - 1 - NEAR_LINES), min(len(lines), line + NEAR_LINES))
    # Nearest the stated line first, so the excerpt shown later is the one meant.
    ordered = sorted(candidates, key=lambda i: abs(i - ((line or 1) - 1)))
    for start in ordered:
        if first not in lines[start]:
            continue
        # The quote may be part of a line, a whole line or a run of lines.
        joined = " ".join(text for text in lines[start : start + len(wanted) + 2] if text)
        if target in joined:
            return start + 1
    return None


def with_evidence(findings: list[Finding], read: Callable[[str], str | None]) -> list[Finding]:
    """Each finding with its quote checked against the file at the reviewed commit.

    ``read`` returns a file's text at that commit, or None when it is not there. A finding
    whose quote is found is ``verified``. One whose quote is missing or not found is
    ``unverified``, and when it claimed to block it is lowered to ``medium`` confidence and
    loses a ``validated`` it gave itself: the reviewer is asked for the line it saw, and a
    finding it cannot quote warns instead of starting a fix cycle."""
    cache: dict[str, str | None] = {}
    checked: list[Finding] = []
    for finding in findings:
        if finding.file not in cache:
            cache[finding.file] = read(finding.file)
        content = cache[finding.file]
        found = content is not None and locate(content, finding.quote, finding.line) is not None
        update: dict[str, Any] = {"evidence": "verified" if found else "unverified"}
        if not found and finding.blocking_level:
            update["validated"] = False
            if finding.confidence == "high":
                update["confidence"] = "medium"
        checked.append(finding.model_copy(update=update))
    return checked


def with_screen_evidence(
    findings: list[Finding], read: Callable[[str], str | None]
) -> list[Finding]:
    """A design review's findings: ``verified`` when the file a finding names is in the reviewed
    commit (the change request needs an owner to go to), ``unverified`` and lowered like any
    other finding when it is not."""
    checked: list[Finding] = []
    for finding in findings:
        found = read(finding.file) is not None
        update: dict[str, Any] = {"evidence": "verified" if found else "unverified"}
        if not found and finding.blocking_level:
            update["validated"] = False
            if finding.confidence == "high":
                update["confidence"] = "medium"
        checked.append(finding.model_copy(update=update))
    return checked


def _listed(finding: Finding) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": finding.id,
        "severity": finding.severity,
        "confidence": finding.confidence,
        "category": finding.category,
        "file": finding.file,
        "summary": finding.summary[:300],
        "validated": finding.validated,
    }
    if finding.line is not None:
        item["line"] = finding.line
    if finding.suggested_fix:
        item["suggested_fix"] = finding.suggested_fix[:1000]
    if finding.quote:
        item["quote"] = finding.quote
    if finding.evidence is not None:
        item["evidence"] = finding.evidence
    if finding.check is not None:
        item["check"] = finding.check
    if finding.check_reason:
        item["check_reason"] = finding.check_reason
    return item


def outcome(
    findings: list[Finding], *, reviewed_commit: str, gate_type: str = "code_review"
) -> GateOutcome:
    """The verdict of a review, recorded as ``gate_type`` (:data:`GATE_TYPES` by role)."""
    blocking = [f for f in findings if f.blocking]
    others = [f for f in findings if not f.blocking]
    noted = [f for f in others if f.severity in {"error", "warning"}]
    status: Literal["pass", "warn", "fail"] = "fail" if blocking else "warn" if noted else "pass"
    return GateOutcome(
        gate_type,
        status,
        blockers=[_listed(f) for f in blocking],
        metrics={
            "reviewed_commit": reviewed_commit,
            "findings": len(findings),
            "blocking": len(blocking),
            "errors": sum(1 for f in findings if f.severity == "error"),
            "warnings": sum(1 for f in findings if f.severity == "warning"),
            "unverified": sum(1 for f in findings if f.evidence == "unverified"),
            "rejected": sum(1 for f in findings if f.check == "rejected"),
            "non_blocking": [_listed(f) for f in others[:MAX_LISTED]],
        },
    )


def change_request(findings: list[Finding]) -> dict[str, Any]:
    """The blocking findings as a change request to the files' owners (04 §9.3)."""
    blocking = [f for f in findings if f.blocking]
    lines: list[str] = []
    for f in blocking:
        where = f"{f.file}:{f.line}" if f.line is not None else f.file
        lines.append(f"- [{f.category}] {where}: {f.summary}")
        if f.suggested_fix:
            lines.append(f"  Suggested fix: {f.suggested_fix}")
    return {
        "target_paths": list(dict.fromkeys(f.file for f in blocking))[:20],
        "reason": "The code review found defects that block the gate.",
        "proposed_change": "\n".join(lines)[:8000],
    }
