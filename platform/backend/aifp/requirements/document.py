"""``docs/requirements.md`` of a release build, written by the platform from the approved scope.

A release's requirements are approved before its build: every feature of the phase is a confirmed
requirement with its story, priority, size and acceptance criteria. Asking a model to extract
them again from the PRD costs a large answer (64 features verbatim ran past the output limit
three times and failed a build) and can only drift from what was approved. The requirements task
of a release build (the planner's ``extract_requirements`` task, or the ``requirements-analysis``
stage) is the platform's instead: :func:`render` writes the document without a model call, and
the design and every task read it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.requirements import features

PATH = "docs/requirements.md"
MAX_EARLIER = 400


def _feature(f: features.Feature) -> list[str]:
    facts = ", ".join(x for x in (f.priority, f"size {f.size}" if f.size else None) if x)
    lines = [f"#### {f.key} {f.title}", "", f"*{facts}*" if facts else ""]
    body = f.description.strip()
    if body:
        lines += ["", body]
    if f.criteria:
        lines += ["", "Acceptance criteria:", *(f"- **{k}** {t}" for k, t in f.criteria)]
    return [*lines, ""]


def markdown(
    project: str,
    release: int,
    current: Sequence[features.Feature],
    earlier: Sequence[features.Feature],
    modules: Mapping[str, str],
    roles: Sequence[str] = (),
) -> str:
    """The document: this phase's features by module in full, what earlier phases delivered, and
    a traceability table from each feature to its acceptance criteria."""
    phase = "Phase 1 (MVP)" if release == 1 else f"Phase {release}"
    lines = [
        f"# Requirements: {project}, {phase}",
        "",
        "The approved product scope of this phase, written by the platform from the confirmed "
        "requirements (the Scope page). Each feature's acceptance criteria are its definition "
        "of done; tests carry the keys (`REQ-...`, `AC-...`).",
        "",
    ]
    if roles:
        lines += [f"Roles: {', '.join(roles)}", ""]
    lines += [f"## {phase}: {len(current)} features", ""]
    module: str | None = None
    for f in current:
        if f.module != module:
            module = f.module
            name = modules.get(module or "", module or "Other")
            lines += [f"### {name}", ""]
        lines += _feature(f)
    if earlier:
        lines += ["## Delivered in earlier phases (keep them working)", ""]
        lines += [f"- {f.key} {f.title}" for f in earlier[:MAX_EARLIER]]
        if len(earlier) > MAX_EARLIER:
            lines.append(f"- and {len(earlier) - MAX_EARLIER} more")
        lines.append("")
    lines += [
        "## Traceability",
        "",
        "| Feature | Module | Acceptance criteria |",
        "| --- | --- | --- |",
    ]
    lines += [
        f"| {f.key} {f.title.replace('|', '/')} | {modules.get(f.module or '', f.module or '')} "
        f"| {', '.join(k for k, _ in f.criteria) or '(none)'} |"
        for f in current
    ]
    return "\n".join(lines).rstrip() + "\n"


async def render(session: AsyncSession, project_id: UUID, release: int) -> str | None:
    """``docs/requirements.md`` of ``release``; None when the release has no approved feature."""
    current = await features.of_release(session, project_id, release)
    if not current:
        return None
    earlier: list[features.Feature] = []
    for number in range(1, release):
        earlier += await features.of_release(session, project_id, number)
    row = (
        await session.execute(
            text(
                "SELECT p.name, s.modules, s.roles FROM projects p LEFT JOIN LATERAL ("
                "SELECT modules, roles FROM project_scopes WHERE project_id = p.id "
                "AND status = 'approved' ORDER BY version DESC LIMIT 1) s ON true "
                "WHERE p.id = :p"
            ),
            {"p": project_id},
        )
    ).one()
    modules = {
        str(m.get("key")): str(m.get("name") or m.get("key"))
        for m in (row.modules or [])
        if isinstance(m, dict)
    }
    roles = [str(r.get("name")) for r in (row.roles or []) if isinstance(r, dict) and r.get("name")]
    return markdown(row.name, release, current, earlier, modules, roles)
