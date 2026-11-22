"""The quality of an approved specification (G-10): what a reviewer would point at before the
build starts. It is shown with the scope and never blocks anything.

Two parts, kept in ``project_scopes.quality``:

- **Checks without a model** (:func:`checks`), computed when the scope is approved
  (:func:`record_checks`): selected features with no acceptance criterion, ``must`` features
  that name neither a screen nor an endpoint (nothing says where a person or a client meets
  them), and roles a feature names that the scope's own roles do not list.
- **Scores from one model call** (:mod:`aifp.agents.specscore`), added afterwards
  (:func:`record_score`): completeness, consistency, clarity, scope and feasibility, 0 to 10
  each, with at most :data:`MAX_GAPS` concrete gaps. When no model is available the checks
  stand alone (``status = checks_only`` with the reason).

``status`` is ``pending`` (checks done, scores awaited), ``scored`` or ``checks_only``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from aifp.requirements.scope import Scope

DIMENSIONS = ("completeness", "consistency", "clarity", "scope", "feasibility")
MAX_GAPS = 5
MAX_GAP_CHARS = 300
MAX_LISTED = 25
_SCREEN = re.compile(
    r"\b(?:screens?|pages?|views?|forms?|dashboards?|dialogs?|modals?|wizards?|panels?|tabs?|"
    r"lists?|tables?|boards?|calendars?|menus?|buttons?|reports?|charts?|inbox|profile|"
    r"settings|portal|timeline|feed|sidebar|toolbar|banner|notifications?)\b",
    re.IGNORECASE,
)
_ENDPOINT = re.compile(
    r"(?i:\b(?:endpoints?|api|apis|webhooks?|routes?)\b)|\b(?:GET|POST|PUT|PATCH|DELETE)\b|"
    r"(?<![\w.])/[a-z][a-z0-9_{}/-]+",
)


@dataclass(frozen=True, slots=True)
class FeatureView:
    """What the checks need of a selected feature."""

    key: str  # its requirement key once approved, else its title
    title: str
    priority: str
    body: str  # story and description
    acceptance: tuple[str, ...]
    roles: tuple[str, ...]


def names_surface(feature: FeatureView) -> bool:
    """Whether the feature says where it is met: a screen (page, form, list, ...) or an
    endpoint (an API, a webhook, a path)."""
    words = " ".join((feature.title, feature.body, *feature.acceptance))
    return _SCREEN.search(words) is not None or _ENDPOINT.search(words) is not None


def _role(name: str) -> str:
    folded = " ".join(name.casefold().split())
    return folded[:-1] if folded.endswith("s") and len(folded) > 3 else folded


def checks(features: Sequence[FeatureView], roles: Sequence[str]) -> dict[str, Any]:
    """The deterministic findings. Each list is capped at :data:`MAX_LISTED`; ``totals`` has
    the full counts."""
    known = {_role(r) for r in roles if r.strip()}
    no_acceptance = [f.key for f in features if not any(a.strip() for a in f.acceptance)]
    no_surface = [f.key for f in features if f.priority == "must" and not names_surface(f)]
    unknown = [
        {"feature": f.key, "role": role}
        for f in features
        for role in dict.fromkeys(f.roles)
        if role.strip() and _role(role) not in known
    ]
    return {
        "features": len(features),
        "no_acceptance": no_acceptance[:MAX_LISTED],
        "must_without_surface": no_surface[:MAX_LISTED],
        "unknown_roles": unknown[:MAX_LISTED],
        "totals": {
            "no_acceptance": len(no_acceptance),
            "must_without_surface": len(no_surface),
            "unknown_roles": len(unknown),
        },
    }


def role_names(scope: Scope) -> list[str]:
    return [str(r.get("name") or "") for r in scope.roles if isinstance(r, dict)]


async def views(session: AsyncSession, scope: Scope) -> list[FeatureView]:
    """The scope's selected features, under their requirement keys."""
    chosen = [i for i in scope.items if i.selected]
    ids = [i.requirement_id for i in chosen if i.requirement_id is not None]
    keys: dict[UUID, str] = {}
    if ids:
        rows = await session.execute(
            text("SELECT id, req_key FROM project_requirements WHERE id = ANY(CAST(:i AS uuid[]))"),
            {"i": ids},
        )
        keys = {row[0]: row[1] for row in rows}
    return [
        FeatureView(
            key=keys.get(i.requirement_id, i.title) if i.requirement_id else i.title,
            title=i.title,
            priority=i.priority,
            body="\n".join(p for p in (i.story, i.description) if p),
            acceptance=tuple(str(a) for a in i.acceptance),
            roles=tuple(str(r) for r in i.roles),
        )
        for i in chosen
    ]


async def record_checks(session: AsyncSession, scope: Scope) -> dict[str, Any]:
    """An approved scope's checks, stored at once (``pending``: the scores follow)."""
    found = checks(await views(session, scope), role_names(scope))
    quality = {"status": "pending", "checks": found, "at": datetime.now(UTC).isoformat()}
    await session.execute(
        text("UPDATE project_scopes SET quality = CAST(:q AS jsonb) WHERE id = :s"),
        {"q": json.dumps(quality), "s": scope.id},
    )
    return quality


def parse_score(raw: str, keys: frozenset[str]) -> dict[str, Any]:
    """The model's scores and gaps, cleaned; raises ``ValueError`` when the answer is not the
    schema. A gap may name a requirement of the specification; any other key is dropped."""
    data = json.loads(raw)
    scores = data.get("scores") if isinstance(data, dict) else None
    if not isinstance(scores, dict):
        msg = "answer has no scores"
        raise ValueError(msg)
    cleaned: dict[str, int] = {}
    for name in DIMENSIONS:
        value = scores.get(name)
        if type(value) is not int:
            msg = f"score {name} is missing"
            raise ValueError(msg)
        cleaned[name] = min(10, max(0, value))
    gaps: list[dict[str, str | None]] = []
    found = data.get("gaps")
    for item in found if isinstance(found, list) else []:
        if not isinstance(item, dict):
            continue
        said = " ".join(str(item.get("gap") or "").split())[:MAX_GAP_CHARS]
        if not said:
            continue
        key = str(item.get("requirement") or "").strip()
        gaps.append({"requirement": key if key in keys else None, "gap": said})
        if len(gaps) == MAX_GAPS:
            break
    return {
        "scores": cleaned,
        "overall": round(sum(cleaned.values()) / len(DIMENSIONS), 1),
        "gaps": gaps,
        "summary": " ".join(str(data.get("summary") or "").split())[:600],
    }


async def record_score(session: AsyncSession, scope_id: UUID, result: dict[str, Any]) -> None:
    """Add the scores (or why there are none) to the stored checks."""
    await session.execute(
        text(
            "UPDATE project_scopes SET quality = COALESCE(quality, '{}'::jsonb) || "
            "CAST(:q AS jsonb) WHERE id = :s"
        ),
        {"q": json.dumps(result), "s": scope_id},
    )
