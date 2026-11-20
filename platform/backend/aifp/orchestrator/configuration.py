"""A project's configuration as one JSON document, and a new project made from one (FR-DEL-06, E9.3,
P9 slice 4).

``export_document`` (``project:export``) writes what a person decided about the project, never
what the platform derived from code or what only makes sense in this installation:

- ``project``: name, description, mode, application type, the stacks, AI mode, autonomy and
  the known settings (``SETTINGS``; ``readiness`` normalised);
- ``requirements``: the unified specification (14 §6.1), each with its key, kind, parent key,
  title, description, priority, module, status and release; not its implementation status,
  evidence or source references (they name documents and code of this project);
- ``brand``: application name, tagline, theme, own colours, sign-in highlights and the logo
  (base64), when the project has one.

``import_document`` fills a project just created from such a document (the api creates it from
``project``, the importer its maintainer): requirements keep their keys and parents and start
``not_implemented``, written by ``user``; the brand goes through the brand service, so the theme,
colours, highlights and logo are checked exactly as when a person sets them (an SVG is rebuilt
from its drawing). Both write an audit entry.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.brand import custom as custom_colors
from aifp.brand import service as brands
from aifp.core.errors import field_error
from aifp.core.ids import uuid7
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.orchestrator import readiness
from aifp.projects.service import ProjectAccess, require

SCHEMA = "aifp.project-configuration"
VERSION = 1
# The project settings a configuration carries (05 §4.2 and the readiness loop's).
SETTINGS = (
    "require_plan_approval",
    "budget_enforced",
    "max_llm_calls_per_run",
    "max_tokens_per_task",
    "max_tokens_per_agent_role",
    "readiness",
)
PROJECT_FIELDS = (
    "name",
    "description",
    "mode",
    "app_type",
    "tech_stack",
    "source_stack",
    "target_stack",
    "ai_mode",
    "autonomy",
)
MAX_REQUIREMENTS = 5000


def settings_of(raw: dict[str, Any] | None) -> dict[str, Any]:
    """The carried settings of ``raw``, ``readiness`` normalised as the loop reads it."""
    kept = {key: value for key, value in (raw or {}).items() if key in SETTINGS}
    if "readiness" in kept:
        kept["readiness"] = asdict(readiness.settings_of({"readiness": kept["readiness"]}))
    return kept


async def export_document(
    session: AsyncSession, access: ProjectAccess, *, user_id: UUID, meta: RequestMeta
) -> dict[str, Any]:
    require(access, ProjectPermission.EXPORT)
    project = access.project
    rows = await session.execute(
        text(
            "SELECT r.req_key, r.kind, p.req_key AS parent, r.title, r.description, r.priority, "
            "r.module_key, r.req_status, r.release_no FROM project_requirements r "
            "LEFT JOIN project_requirements p ON p.id = r.parent_id "
            "WHERE r.project_id = :p ORDER BY r.req_key"
        ),
        {"p": project.id},
    )
    requirements = [
        {
            "key": row.req_key,
            "kind": row.kind,
            "parent": row.parent,
            "title": row.title,
            "description": row.description,
            "priority": row.priority,
            "module_key": row.module_key,
            "status": row.req_status,
            "release_no": row.release_no,
        }
        for row in rows
    ]
    brand = await brands.get(session, project.id)
    logo = await brands.stored_logo(session, project.id)
    document: dict[str, Any] = {
        "schema": SCHEMA,
        "version": VERSION,
        "exported_at": datetime.now(UTC).isoformat(),
        "project": {
            **{name: getattr(project, name) for name in PROJECT_FIELDS},
            "settings": settings_of(project.settings),
        },
        "requirements": requirements,
        "brand": {
            "app_name": brand.app_name,
            "tagline": brand.tagline,
            "theme_key": brand.theme_key,
            "colors": brand.custom.get("colors"),
            "highlights": list(brand.highlights) or None,
            "logo": (
                {"media_type": logo[1], "data": base64.b64encode(logo[0]).decode("ascii")}
                if logo is not None
                else None
            ),
        }
        if brand.stored
        else None,
    }
    await audit.record(
        session,
        action="project.configuration_export",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={"requirements": len(requirements)},
    )
    return document


def _ordered(requirements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parents before children; every parent named must be in the document."""
    keys = [r["key"] for r in requirements]
    if len(set(keys)) != len(keys):
        raise field_error("requirements", "Two requirements have the same key")
    by_key = {r["key"]: r for r in requirements}
    done: set[str] = set()
    ordered: list[dict[str, Any]] = []

    def visit(item: dict[str, Any], path: tuple[str, ...]) -> None:
        if item["key"] in done:
            return
        parent = item.get("parent")
        if parent is not None:
            if parent not in by_key:
                raise field_error("requirements", f"{item['key']} names a parent not in the file")
            if parent in path:
                raise field_error("requirements", f"{item['key']} is its own ancestor")
            visit(by_key[parent], (*path, item["key"]))
        done.add(item["key"])
        ordered.append(item)

    for item in requirements:
        visit(item, ())
    return ordered


async def import_document(
    session: AsyncSession,
    access: ProjectAccess,
    document: dict[str, Any],
    *,
    user_id: UUID,
    meta: RequestMeta,
) -> None:
    """Fill the new project of ``access`` from a validated configuration document."""
    project = access.project
    requirements = _ordered(list(document.get("requirements") or []))
    kinds = {r["key"]: r["kind"] for r in requirements}
    ids: dict[str, UUID] = {}
    for item in requirements:
        parent_key = item.get("parent")
        if parent_key is not None and kinds[parent_key] == "acceptance_criterion":
            msg = f"{item['key']}: an acceptance criterion cannot have children"
            raise field_error("requirements", msg)
        parent = ids[parent_key] if parent_key is not None else None
        ids[item["key"]] = uuid7()
        await session.execute(
            text(
                "INSERT INTO project_requirements (id, organization_id, project_id, req_key, "
                "kind, parent_id, title, description, priority, module_key, req_status, "
                "release_no, created_by) VALUES (:id, :o, :p, :key, :kind, :parent, :title, "
                ":description, :priority, :module, :status, :release, 'user')"
            ),
            {
                "id": ids[item["key"]],
                "o": project.organization_id,
                "p": project.id,
                "key": item["key"],
                "kind": item["kind"],
                "parent": parent,
                "title": item["title"],
                "description": item.get("description") or "",
                "priority": item.get("priority") or "should",
                "module": item.get("module_key"),
                "status": item.get("status") or "draft",
                "release": item.get("release_no"),
            },
        )

    brand = document.get("brand")
    if brand:
        colors: custom_colors.Custom | None = None
        if brand.get("colors"):
            try:
                colors = custom_colors.Custom(**brand["colors"])
            except TypeError as exc:
                raise field_error("brand.colors", "Unknown colour settings") from exc
        await brands.update(
            session,
            access,
            user_id=user_id,
            app_name=brand.get("app_name"),
            tagline=brand.get("tagline"),
            theme_key=brand.get("theme_key"),
            colors=colors,
            highlights=brand.get("highlights"),
        )
        logo = brand.get("logo")
        if logo:
            try:
                data = base64.b64decode(logo["data"], validate=True)
            except (binascii.Error, ValueError) as exc:
                raise field_error("brand.logo", "The logo is not valid base64") from exc
            await brands.set_logo(session, access, data, user_id=user_id)

    await audit.record(
        session,
        action="project.configuration_import",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={
            "requirements": len(requirements),
            "brand": bool(brand),
            "settings": sorted(document["project"].get("settings") or {}),
        },
    )
