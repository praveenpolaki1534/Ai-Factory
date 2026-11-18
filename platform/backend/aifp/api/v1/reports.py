"""Reports (13 §2.24): the report artifacts of a project's runs.

- ``GET /projects/{project_id}/reports`` (``project:view``): the project's report artifacts,
  newest first; ``?type=`` narrows to one type. Report types are the ``task_artifacts`` types
  listed in 05 §4.4; the ``migration_reports`` half of 13 §2.24 arrives with P6.
- ``GET /projects/{project_id}/screenshots/{screenshot_id}``: a screenshot the source analysis
  took of a page of the imported application (P6 UI slice 2), as ``image/png``.
- ``GET /projects/{project_id}/reports/{report_id}``: one report with its content. JSON reports
  come back parsed in ``content``, anything else as text. The id is the artifact's id with the
  ``ta_`` prefix of 13 §2.24.

Built in P5 for ``source_analysis`` (the AppModel of an imported application, written by an
``analyze`` run with ``include_repository``).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, not_found, problem
from aifp.core.objectstore import ObjectStore
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require

router = APIRouter(tags=["reports"])

ReportType = Literal[
    "source_analysis",
    "architecture_report",
    "dependency_inventory",
    "api_inventory",
    "db_inventory",
    "feature_inventory",
    "tech_debt_report",
    "security_report",
    "code_quality_report",
    "modernization_plan_draft",
    "impact_report",
    "change_report",
    "equivalence_report",
    "db_verification_report",
    "test_report",
    "delivery_report",
]
REPORT_TYPES: tuple[str, ...] = ReportType.__args__  # type: ignore[attr-defined]
MAX_CONTENT_BYTES = 16 * 1024 * 1024
PREFIX = "ta_"


class ReportOut(BaseModel):
    id: str
    type: str
    name: str
    run_id: UUID
    media_type: str
    size_bytes: int
    metadata: dict[str, Any]
    created_at: datetime


class ReportListOut(BaseModel):
    items: list[ReportOut]


class ReportDetailOut(ReportOut):
    content: Any


def _out(row: Any) -> ReportOut:
    return ReportOut(
        id=f"{PREFIX}{row.id}",
        type=row.type,
        name=row.name,
        run_id=row.run_id,
        media_type=row.media_type,
        size_bytes=row.size_bytes,
        metadata=row.metadata or {},
        created_at=row.created_at,
    )


@router.get("/projects/{project_id}/reports", response_model=ReportListOut)
async def list_reports(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    report_type: Annotated[ReportType | None, Query(alias="type")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ReportListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        rows = (
            await db.execute(
                text(
                    "SELECT id, type, name, run_id, media_type, size_bytes, metadata, created_at "
                    "FROM task_artifacts WHERE project_id = :p AND type = ANY(:types) "
                    "ORDER BY created_at DESC, id DESC LIMIT :n"
                ),
                {
                    "p": project_id,
                    "types": [report_type] if report_type else list(REPORT_TYPES),
                    "n": limit,
                },
            )
        ).all()
    return ReportListOut(items=[_out(r) for r in rows])


@router.get("/projects/{project_id}/reports/{report_id}", response_model=ReportDetailOut)
async def get_report(
    project_id: UUID, report_id: str, request: Request, db: DbDep, principal: PrincipalDep
) -> ReportDetailOut:
    try:
        artifact_id = UUID(report_id.removeprefix(PREFIX)) if report_id.startswith(PREFIX) else None
    except ValueError:
        artifact_id = None
    if artifact_id is None:
        raise not_found()
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        row = (
            await db.execute(
                text(
                    "SELECT id, type, name, run_id, media_type, size_bytes, metadata, created_at, "
                    "inline_content, object_key FROM task_artifacts "
                    "WHERE id = :id AND project_id = :p AND type = ANY(:types)"
                ),
                {"id": artifact_id, "p": project_id, "types": list(REPORT_TYPES)},
            )
        ).one_or_none()
    if row is None:
        raise not_found()
    if row.inline_content is not None:
        body = str(row.inline_content)
    else:
        if row.size_bytes > MAX_CONTENT_BYTES:
            raise problem(
                ProblemCode.PAYLOAD_TOO_LARGE, 413, "The report is too large to return inline"
            )
        store: ObjectStore = request.app.state.object_store
        body = (await store.read_head(row.object_key, MAX_CONTENT_BYTES)).decode("utf-8")
    content: Any = body
    if row.media_type == "application/json":
        try:
            content = json.loads(body)
        except ValueError:
            content = body
    return ReportDetailOut(**_out(row).model_dump(), content=content)


MAX_SCREENSHOT_BYTES = 4 * 1024 * 1024


@router.get(
    "/projects/{project_id}/screenshots/{screenshot_id}",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
async def get_screenshot(
    project_id: UUID, screenshot_id: str, request: Request, db: DbDep, principal: PrincipalDep
) -> Response:
    """A screenshot of a page of the imported application (P6 UI slice 2), as the source
    analysis took it: the PNG itself (``ta_`` id from the report's ``screenshots``)."""
    try:
        artifact_id = UUID(screenshot_id.removeprefix(PREFIX))
    except ValueError:
        raise not_found() from None
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        row = (
            await db.execute(
                text(
                    "SELECT object_key, size_bytes FROM task_artifacts WHERE id = :id "
                    "AND project_id = :p AND type = 'screenshot' AND media_type = 'image/png'"
                ),
                {"id": artifact_id, "p": project_id},
            )
        ).one_or_none()
    if row is None or row.object_key is None or row.size_bytes > MAX_SCREENSHOT_BYTES:
        raise not_found()
    store: ObjectStore = request.app.state.object_store
    data = await store.read_head(row.object_key, MAX_SCREENSHOT_BYTES)
    # A stored screenshot never changes; it is the tenant's, so it is cached privately only.
    return Response(
        content=data,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )
