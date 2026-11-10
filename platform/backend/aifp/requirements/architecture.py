"""The architecture store (05 §4.3, 13 §2.14): the architect's ``architecture_spec`` as rows.

The architect finishes ``design_architecture`` with its report's ``role_payload`` in the 04 §11.2
shape. :func:`record` validates it and stores a new ``project_architectures`` version with its
``project_modules``:

- a version is ``approved`` when it is recorded, because the task has passed its gates and the
  run builds on it; the previous approved version becomes ``superseded``. A separate approval
  of a draft by a person is not built;
- a module's key is its name as a slug; its kind follows its paths (``backend``, ``frontend``,
  ``shared`` for both or neither); the requirements a module names get its ``module_key`` when
  they have none;
- an identical spec is not stored twice.

:func:`markdown` renders a version for people and for the ``architecture_summary`` memory.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import not_found
from aifp.core.ids import uuid7
from aifp.events.service import emit
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import ProjectAccess, require

MAX_MODULES = 100
_SLUG = re.compile(r"[^a-z0-9_.-]+")
_COLUMNS = (
    "id, version, status, summary, stack, components, data_model, decisions, created_at, "
    "approved_at"
)


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class ModuleSpec(_Lenient):
    name: str = Field(min_length=1, max_length=120)
    responsibility: str = Field(default="", max_length=2000)
    requirements: list[str] = Field(default_factory=list, max_length=200)
    depends_on: list[str] = Field(default_factory=list, max_length=50)
    backend_paths: list[str] = Field(default_factory=list, max_length=50)
    frontend_paths: list[str] = Field(default_factory=list, max_length=50)


class ArchitectureSpec(_Lenient):
    """04 §11.2. Unknown fields are ignored; the parts kept as documents stay free-form."""

    style: str = Field(default="", max_length=60)
    rationale: str = Field(default="", max_length=8000)
    stack: dict[str, Any] = Field(default_factory=dict)
    modules: list[ModuleSpec] = Field(default_factory=list, max_length=MAX_MODULES)
    api_contract: dict[str, Any] = Field(default_factory=dict)
    auth: dict[str, Any] = Field(default_factory=dict)
    data_model: dict[str, Any] = Field(default_factory=dict)
    integrations: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    nfr_decisions: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    adrs: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


@dataclass(frozen=True, slots=True)
class Architecture:
    id: UUID
    version: int
    status: str
    summary: str
    stack: dict[str, Any]
    components: list[dict[str, Any]]
    data_model: dict[str, Any]
    decisions: list[dict[str, Any]]
    created_at: datetime
    approved_at: datetime | None


@dataclass(frozen=True, slots=True)
class Module:
    id: UUID
    module_key: str
    name: str
    kind: str
    description: str | None
    paths: list[str]
    depends_on: list[str]
    owner_role: str | None
    status: str
    requirements: list[str]


def parse(payload: Any) -> ArchitectureSpec | None:
    """The spec in a report's ``role_payload`` (bare or under ``architecture_spec``), if any."""
    if not isinstance(payload, dict):
        return None
    candidate = payload.get("architecture_spec", payload)
    if not isinstance(candidate, dict):
        return None
    try:
        spec = ArchitectureSpec.model_validate(candidate)
    except ValidationError:
        return None
    return spec if spec.modules or spec.stack else None


def slug(name: str) -> str:
    value = _SLUG.sub("-", name.strip().lower()).strip("-._")
    return value[:80] or "module"


def _kind(module: ModuleSpec) -> str:
    if module.backend_paths and not module.frontend_paths:
        return "backend"
    if module.frontend_paths and not module.backend_paths:
        return "frontend"
    return "shared"


def _summary(spec: ArchitectureSpec) -> str:
    head = spec.style.replace("_", " ").strip()
    parts = [p for p in (head.capitalize() if head else "", spec.rationale) if p]
    return (
        ". ".join(parts) if len(parts) == 2 and not parts[0].endswith(".") else " ".join(parts)
    )[:20_000] or "Architecture"


def _columns(spec: ArchitectureSpec) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    components: list[dict[str, Any]] = [
        {"type": "module", "key": slug(m.name), **m.model_dump()} for m in spec.modules
    ]
    components += [{"type": "integration", **i} for i in spec.integrations]
    decisions: list[dict[str, Any]] = [{"type": "nfr", **d} for d in spec.nfr_decisions]
    decisions += [{"type": "adr", **a} for a in spec.adrs]
    if spec.auth:
        decisions.append({"type": "auth", **spec.auth})
    if spec.api_contract:
        decisions.append({"type": "api_contract", **spec.api_contract})
    return components, decisions


def markdown(architecture: Architecture) -> str:
    """A version as Markdown: overview, stack, modules, and the decisions that have a title."""
    lines = [f"# Architecture v{architecture.version}", "", architecture.summary, ""]
    if architecture.stack:
        lines += ["## Stack", ""]
        lines += [f"- **{key}:** {value}" for key, value in sorted(architecture.stack.items())]
        lines.append("")
    modules = [c for c in architecture.components if c.get("type") == "module"]
    if modules:
        lines += ["## Modules", ""]
        for module in modules:
            lines.append(f"### {module.get('name')}")
            if module.get("responsibility"):
                lines.append(str(module["responsibility"]))
            paths = [*module.get("backend_paths", []), *module.get("frontend_paths", [])]
            if paths:
                lines.append("- Paths: " + ", ".join(f"`{p}`" for p in paths))
            if module.get("depends_on"):
                lines.append("- Depends on: " + ", ".join(module["depends_on"]))
            if module.get("requirements"):
                lines.append("- Requirements: " + ", ".join(module["requirements"]))
            lines.append("")
    integrations = [c for c in architecture.components if c.get("type") == "integration"]
    if integrations:
        lines += ["## Integrations", ""]
        lines += [
            f"- {i.get('name')}" + (f" ({i['mode']})" if i.get("mode") else "")
            for i in integrations
        ]
        lines.append("")
    entities = architecture.data_model.get("entities") or []
    names = [str(e.get("name")) for e in entities if isinstance(e, dict) and e.get("name")]
    if names:
        lines += ["## Data model", "", "Entities: " + ", ".join(names), ""]
    decided = []
    for decision in architecture.decisions:
        if decision.get("type") == "nfr" and decision.get("decision"):
            decided.append(f"- {decision.get('requirement') or 'NFR'}: {decision['decision']}")
        elif decision.get("type") == "adr" and decision.get("title"):
            decided.append(f"- {decision.get('id') or 'ADR'}: {decision['title']}")
        elif decision.get("type") == "auth" and decision.get("scheme"):
            decided.append(f"- Authentication: {decision['scheme']}")
    if decided:
        lines += ["## Decisions", "", *decided, ""]
    return "\n".join(lines).rstrip() + "\n"


def _row(row: Any) -> Architecture:
    return Architecture(
        row[0],
        row[1],
        row[2],
        row[3],
        dict(row[4]),
        list(row[5]),
        dict(row[6]),
        list(row[7]),
        row[8],
        row[9],
    )


async def record(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    spec: ArchitectureSpec,
    agent_execution_id: UUID | None = None,
) -> tuple[Architecture, bool]:
    """Store ``spec`` as the project's approved architecture: (version, whether it is new)."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"architecture:{project_id}"},
    )
    components, decisions = _columns(spec)
    summary = _summary(spec)
    fingerprint = hashlib.sha256(
        json.dumps(
            [summary, spec.stack, components, spec.data_model, decisions],
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()
    latest = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM project_architectures "  # noqa: S608 - fixed columns
                "WHERE project_id = :p ORDER BY version DESC LIMIT 1"
            ),
            {"p": project_id},
        )
    ).one_or_none()
    if latest is not None:
        current = _row(latest)
        same = hashlib.sha256(
            json.dumps(
                [
                    current.summary,
                    current.stack,
                    current.components,
                    current.data_model,
                    current.decisions,
                ],
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
        if same == fingerprint and current.status == "approved":
            return current, False
    version = (latest[1] if latest is not None else 0) + 1
    architecture_id = uuid7()
    await session.execute(
        text(
            "UPDATE project_architectures SET status = 'superseded' "
            "WHERE project_id = :p AND status = 'approved'"
        ),
        {"p": project_id},
    )
    await session.execute(
        text(
            "INSERT INTO project_architectures (id, organization_id, project_id, version, status, "
            "summary, stack, components, data_model, decisions, created_by_agent_execution_id, "
            "approved_at) VALUES (:id, :o, :p, :v, 'approved', :summary, CAST(:stack AS jsonb), "
            "CAST(:components AS jsonb), CAST(:model AS jsonb), CAST(:decisions AS jsonb), :e, "
            "now())"
        ),
        {
            "id": architecture_id,
            "o": organization_id,
            "p": project_id,
            "v": version,
            "summary": summary,
            "stack": json.dumps(spec.stack, default=str),
            "components": json.dumps(components, default=str),
            "model": json.dumps(spec.data_model, default=str),
            "decisions": json.dumps(decisions, default=str),
            "e": agent_execution_id,
        },
    )
    seen: set[str] = set()
    for module in spec.modules:
        key = slug(module.name)
        if key in seen:
            continue
        seen.add(key)
        await session.execute(
            text(
                "INSERT INTO project_modules (id, organization_id, project_id, architecture_id, "
                "module_key, name, kind, description, paths, depends_on) VALUES (:id, :o, :p, "
                ":a, :key, :name, :kind, :description, CAST(:paths AS text[]), "
                "CAST(:deps AS text[]))"
            ),
            {
                "id": uuid7(),
                "o": organization_id,
                "p": project_id,
                "a": architecture_id,
                "key": key,
                "name": module.name,
                "kind": _kind(module),
                "description": module.responsibility or None,
                "paths": [*module.backend_paths, *module.frontend_paths],
                "deps": [slug(d) for d in module.depends_on if d.strip()],
            },
        )
        if module.requirements:
            await session.execute(
                text(
                    "UPDATE project_requirements SET module_key = :key WHERE project_id = :p "
                    "AND module_key IS NULL AND req_key = ANY(CAST(:keys AS text[]))"
                ),
                {"key": key[:100], "p": project_id, "keys": module.requirements},
            )
    await emit(
        session,
        organization_id=organization_id,
        project_id=project_id,
        type="architecture.recorded",
        data={"architecture_id": str(architecture_id), "version": version, "modules": len(seen)},
    )
    stored = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM project_architectures WHERE id = :id"  # noqa: S608
            ),
            {"id": architecture_id},
        )
    ).one()
    return _row(stored), True


async def current(session: AsyncSession, access: ProjectAccess) -> Architecture:
    """The approved architecture, else the latest version; 404 when there is none."""
    require(access, ProjectPermission.VIEW)
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM project_architectures WHERE project_id = :p "  # noqa: S608
                "ORDER BY (status = 'approved') DESC, version DESC LIMIT 1"
            ),
            {"p": access.project.id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return _row(row)


async def versions(session: AsyncSession, access: ProjectAccess) -> list[Architecture]:
    require(access, ProjectPermission.VIEW)
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM project_architectures WHERE project_id = :p "  # noqa: S608
            "ORDER BY version DESC LIMIT 200"
        ),
        {"p": access.project.id},
    )
    return [_row(r) for r in rows]


async def modules(session: AsyncSession, access: ProjectAccess) -> list[Module]:
    """The modules of the current architecture, with the requirements assigned to each."""
    require(access, ProjectPermission.VIEW)
    rows = await session.execute(
        text(
            "SELECT m.id, m.module_key, m.name, m.kind, m.description, m.paths, m.depends_on, "
            "m.owner_role, m.status, COALESCE((SELECT array_agg(r.req_key ORDER BY r.req_key) "
            "  FROM project_requirements r WHERE r.project_id = m.project_id "
            "  AND r.module_key = m.module_key), '{}') "
            "FROM project_modules m WHERE m.architecture_id = (SELECT id FROM "
            "  project_architectures WHERE project_id = :p "
            "  ORDER BY (status = 'approved') DESC, version DESC LIMIT 1) ORDER BY m.module_key"
        ),
        {"p": access.project.id},
    )
    return [
        Module(
            id=r[0],
            module_key=r[1],
            name=r[2],
            kind=r[3],
            description=r[4],
            paths=list(r[5]),
            depends_on=list(r[6]),
            owner_role=r[7],
            status=r[8],
            requirements=list(r[9]),
        )
        for r in rows
    ]
