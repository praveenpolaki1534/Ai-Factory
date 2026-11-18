"""What the agents are asked to fix: a scorecard's findings as one change request (04 §10.8).

The request names each check that did not pass in the scorecard's own words: what is wrong, how
to fix it and where (files and lines). Failures come first, then the heaviest checks. A round
asks for at most :data:`MAX_FINDINGS`; the next round picks up what is left. No model call.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

MAX_FINDINGS = 12
PLACES_PER_FINDING = 6
# Well under the feature request's 20,000 characters.
MAX_CHARS = 12_000
_RANK = {"fail": 0, "warn": 1, "pass": 2}
_STATUS = {"fail": "failing", "warn": "to improve"}

# Sent with the request as the run's constraints: the planner and every task see them.
CONSTRAINTS = (
    "Keep every existing feature, screen, endpoint and behaviour; change only what a finding "
    "names, and what the change needs.",
    "Do not delete, skip or weaken tests; add or update the tests of every change.",
    "Follow the platform's production standards for the backend, the frontend and delivery.",
)


def findings(card: Mapping[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(area, check) for each check that did not pass: failures first, the heaviest first,
    then in the scorecard's order."""
    found = [
        (area, check)
        for area in card.get("areas") or []
        if isinstance(area, dict)
        for check in area.get("checks") or []
        if isinstance(check, dict) and check.get("status") in _STATUS
    ]
    found.sort(key=lambda f: (_RANK[f[1]["status"]], -int(f[1].get("weight") or 0)))
    return found


def _place(evidence: Mapping[str, Any]) -> str:
    line = evidence.get("line")
    return f"{evidence.get('file')}:{line}" if line else str(evidence.get("file"))


def fix_request(
    card: Mapping[str, Any],
    *,
    target: float,
    round_no: int,
    max_rounds: int,
    max_findings: int = MAX_FINDINGS,
) -> tuple[str, int]:
    """The change request of one round, and how many findings it names."""
    head = (
        "Raise the production readiness of the application before it is delivered. An automatic "
        f"review scored the current version {card.get('overall', 0)}/10 against a production "
        f"checklist; the target is {target}. This is round {round_no} of {max_rounds}: fix the "
        "findings below in the existing code, the heaviest first. Each one is checked again "
        "automatically after this change, from the files and lines it names and any others "
        "like them."
    )
    parts: list[str] = []
    length = len(head)
    for area, check in findings(card)[:max_findings]:
        evidence = [e for e in check.get("evidence") or [] if isinstance(e, dict)]
        where = [_place(e) for e in evidence[:PLACES_PER_FINDING]]
        more = len(evidence) - len(where)
        lines = [
            f"{len(parts) + 1}. {area.get('label')}, {check.get('label')} "
            f"({_STATUS[check['status']]}): {check.get('detail')}"
        ]
        if check.get("fix"):
            lines.append(f"   Fix: {check['fix']}")
        if where:
            lines.append(
                f"   Where: {', '.join(where)}" + (f", and {more} more places" if more > 0 else "")
            )
        part = "\n".join(lines)
        if length + len(part) + 2 > MAX_CHARS:
            break
        parts.append(part)
        length += len(part) + 2
    return f"{head}\n\n" + "\n\n".join(parts), len(parts)
