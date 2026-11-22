"""The ``code_review`` gate: the reviewer's findings as a gate result v2 (04 §11.5, 08 §B2).

The reviewer (role ``code_review``, read-only) reports ``role_payload.findings``. Code decides
the verdict, never the model: a finding blocks when it is an ``error`` and either
high-confidence or validated; any other warning or error makes the gate ``warn``.

The security reviewer reports in the same shape, and so does the designer's review of built
screens (role ``uiux``, category ``design``: what it saw in the browser and could not fix in
its own paths), so all three go through one cycle: blocking findings become a change request to
the files' owners, and the review runs again after their fix.
"""

from __future__ import annotations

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


SUMMARY_MAX = 1000
FIX_MAX = 4000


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

    @field_validator("summary", "suggested_fix", mode="before")
    @classmethod
    def _cut(cls, value: object, info: ValidationInfo) -> object:
        """A finding that says too much is cut, not refused: a refused report costs the whole
        review attempt, and the finding's first thousand characters carry its point."""
        limit = SUMMARY_MAX if info.field_name == "summary" else FIX_MAX
        if isinstance(value, str) and len(value) > limit:
            return value[: limit - 1].rstrip() + "…"
        return value

    @property
    def blocking(self) -> bool:
        return self.severity == "error" and (self.confidence == "high" or self.validated)


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    findings: Annotated[list[Finding], Field(max_length=MAX_FINDINGS)]


class InvalidFindingsError(ValueError):
    """The report's ``role_payload`` does not follow the review contract."""


def parse(role_payload: dict[str, Any]) -> list[Finding]:
    """The findings of a review report. A review that found nothing says ``findings: []``; a
    report without the key is invalid, so a reviewer cannot pass by saying nothing."""
    if "findings" not in role_payload:
        msg = "role_payload.findings is required (an empty list when nothing was found)"
        raise InvalidFindingsError(msg)
    try:
        return _Payload.model_validate(role_payload).findings
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        msg = f"role_payload.{where}: {first['msg']}"
        raise InvalidFindingsError(msg) from exc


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
    return item


def outcome(findings: list[Finding], *, reviewed_commit: str) -> GateOutcome:
    blocking = [f for f in findings if f.blocking]
    others = [f for f in findings if not f.blocking]
    noted = [f for f in others if f.severity in {"error", "warning"}]
    status: Literal["pass", "warn", "fail"] = "fail" if blocking else "warn" if noted else "pass"
    return GateOutcome(
        "code_review",
        status,
        blockers=[_listed(f) for f in blocking],
        metrics={
            "reviewed_commit": reviewed_commit,
            "findings": len(findings),
            "blocking": len(blocking),
            "errors": sum(1 for f in findings if f.severity == "error"),
            "warnings": sum(1 for f in findings if f.severity == "warning"),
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
