"""Read models over the requirements store (13 §2.14): the unified specification and the
traceability matrix.

- :func:`spec` renders the current requirements as Markdown, grouped by kind with children
  under their parents, and lists what needs a person: conflicts (by group), ambiguities and the
  source documents, and the assumptions recorded for questions nobody answered before a scope
  was approved (:mod:`aifp.requirements.questions`). ``version`` grows with every addition and
  edit (the sum of the
  requirements' versions), so a client can tell whether the specification changed.
- :func:`traceability` gives one row per requirement with its sources, tasks, files, tests and
  gates from ``requirement_links``, and coverage totals: a requirement is *implemented* when it
  has an ``implemented_by`` task or file, *verified* when it has a ``verified_by`` test or gate.
  These are link counts; ``impl_status`` itself is computed from gate evidence (08 §B4).
"""

from __future__ import annotations

import csv
import io
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.iam.policy import ProjectPermission
from aifp.projects.service import ProjectAccess, require
from aifp.requirements import questions
from aifp.requirements.service import _COLUMNS, Requirement

HEADINGS = (
    ("functional", "Functional requirements"),
    ("user_story", "User stories"),
    ("non_functional", "Non-functional requirements"),
    ("constraint", "Constraints"),
    ("acceptance_criterion", "Acceptance criteria"),
)
HIDDEN = frozenset({"rejected", "duplicate", "superseded"})
MAX_ROWS = 5000


async def _all(session: AsyncSession, project_id: UUID) -> list[Requirement]:
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM project_requirements WHERE project_id = :p "  # noqa: S608
            "ORDER BY req_key LIMIT :n"
        ),
        {"p": project_id, "n": MAX_ROWS},
    )
    return [Requirement(*row) for row in rows]


def _entry(requirement: Requirement, children: list[Requirement], depth: int = 0) -> list[str]:
    pad = "  " * depth
    status = requirement.req_status
    flag = "" if status in {"draft", "confirmed"} else f" _{status}_"
    lines = [f"{pad}- **{requirement.req_key}** ({requirement.priority}) {requirement.title}{flag}"]
    body = requirement.description.strip()
    if body and depth == 0:
        first = body.split("\n", 1)[0][:300]
        if first != requirement.title:
            lines.append(f"{pad}  {first}")
    for child in children:
        lines += _entry(child, [], depth + 1)
    return lines


async def spec(session: AsyncSession, access: ProjectAccess) -> dict[str, Any]:
    require(access, ProjectPermission.VIEW)
    project = access.project
    rows = await _all(session, project.id)
    shown = [r for r in rows if r.req_status not in HIDDEN]
    by_parent: dict[UUID, list[Requirement]] = {}
    for row in shown:
        if row.parent_id is not None:
            by_parent.setdefault(row.parent_id, []).append(row)
    ids = {r.id for r in shown}
    lines = [f"# {project.name}: specification", ""]
    for kind, heading in HEADINGS:
        of_kind = [r for r in shown if r.kind == kind]
        top = [r for r in of_kind if r.parent_id is None or r.parent_id not in ids]
        if not top:
            continue
        lines += [f"## {heading}", ""]
        for row in top:
            lines += _entry(row, by_parent.get(row.id, []))
        lines.append("")
    assumed = await questions.assumptions(session, project.id)
    if assumed:
        lines += [
            "## Open assumptions",
            "",
            "Questions nobody answered before the scope was approved; the build assumes:",
            "",
            *questions.assumed_lines(assumed),
            "",
        ]
    groups: dict[UUID, list[Requirement]] = {}
    for row in rows:
        if row.conflict_group_id is not None and row.req_status == "conflicting":
            groups.setdefault(row.conflict_group_id, []).append(row)
    documents = await session.execute(
        text(
            "SELECT DISTINCT d.id, d.filename, d.doc_kind FROM requirement_links l "
            "JOIN document_chunks c ON c.id = l.target_id "
            "JOIN project_documents d ON d.id = c.document_id "
            "WHERE l.project_id = :p AND l.relation = 'derived_from' "
            "AND l.target_kind = 'document_chunk' ORDER BY d.filename"
        ),
        {"p": project.id},
    )
    return {
        "markdown": "\n".join(lines).rstrip() + "\n",
        "version": sum(r.version for r in rows),
        "requirements_count": len(shown),
        "conflicts": [
            {
                "conflict_group_id": str(group),
                "requirements": [
                    {"id": str(r.id), "req_key": r.req_key, "title": r.title} for r in members
                ],
            }
            for group, members in sorted(groups.items(), key=lambda item: item[1][0].req_key)
        ],
        "ambiguities": [
            {"id": str(r.id), "req_key": r.req_key, "note": r.ambiguity_notes}
            for r in shown
            if r.ambiguity_notes
        ],
        "sources": [
            {"document_id": str(d[0]), "filename": d[1], "doc_kind": d[2]} for d in documents
        ],
        "assumptions": [
            {
                "id": str(q.id),
                "requirement_keys": q.requirement_keys,
                "question": q.question,
                "assumption": str((q.answer or {}).get("assumption") or ""),
            }
            for q in assumed
        ],
    }


_BUCKETS = {
    ("derived_from", "document_chunk"): "sources",
    ("implemented_by", "task"): "tasks",
    ("implemented_by", "file"): "files",
    ("implemented_by", "symbol"): "files",
    ("implemented_by", "endpoint"): "endpoints",
    ("verified_by", "test"): "tests",
    ("verified_by", "gate"): "gates",
}


async def traceability(session: AsyncSession, access: ProjectAccess) -> dict[str, Any]:
    require(access, ProjectPermission.VIEW)
    project = access.project
    rows = [r for r in await _all(session, project.id) if r.req_status not in HIDDEN]
    links = await session.execute(
        text(
            "SELECT requirement_id, relation, target_kind, target_id, target_ref "
            "FROM requirement_links WHERE project_id = :p ORDER BY created_at, id"
        ),
        {"p": project.id},
    )
    cells: dict[UUID, dict[str, list[str]]] = {}
    for requirement_id, relation, target_kind, target_id, target_ref in links:
        bucket = _BUCKETS.get((relation, target_kind))
        if bucket is None:
            continue
        value = target_ref or str(target_id)
        found = cells.setdefault(requirement_id, {}).setdefault(bucket, [])
        if value not in found:
            found.append(value)
    out = []
    implemented = verified = 0
    for row in rows:
        cell = cells.get(row.id, {})
        has_impl = bool(cell.get("tasks") or cell.get("files"))
        has_test = bool(cell.get("tests") or cell.get("gates"))
        implemented += has_impl
        verified += has_test
        out.append(
            {
                "id": str(row.id),
                "req_key": row.req_key,
                "kind": row.kind,
                "title": row.title,
                "priority": row.priority,
                "req_status": row.req_status,
                "impl_status": row.impl_status,
                **{
                    name: cell.get(name, [])
                    for name in ("sources", "tasks", "files", "endpoints", "tests", "gates")
                },
            }
        )
    return {
        "rows": out,
        "totals": {
            "requirements": len(rows),
            "with_implementation": implemented,
            "with_verification": verified,
            "implemented": sum(1 for r in rows if r.impl_status == "implemented"),
        },
    }


CSV_COLUMNS = (
    "req_key",
    "kind",
    "title",
    "priority",
    "req_status",
    "impl_status",
    "sources",
    "tasks",
    "files",
    "endpoints",
    "tests",
    "gates",
)


def to_csv(matrix: dict[str, Any]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in matrix["rows"]:
        values = []
        for column in CSV_COLUMNS:
            value = row[column]
            cell = "; ".join(value) if isinstance(value, list) else str(value)
            # Spreadsheet formula injection: a leading =, +, - or @ is neutralised.
            values.append("'" + cell if cell[:1] in {"=", "+", "-", "@"} else cell)
        writer.writerow(values)
    return out.getvalue()
