"""The application knowledge base of a project's current version (``project:view_code``, 17 §4).

- ``GET /projects/{id}/knowledge``: ``ready`` with the nine documents (name, title, size) and a
  summary of what the application is made of; ``pending`` while the worker builds it (the
  request queued it); ``failed`` with why, when the last build ran out of deliveries (asked
  again after ``retry_at``, the request queues a new one); ``unavailable`` before the project
  has code.
- ``GET /projects/{id}/knowledge/{name}``: one document as Markdown (``409`` while it is being
  built or after its build failed, ``404`` for a name that is not one of the nine).

Built once per commit (:mod:`aifp.knowledge.service`), with no model and nothing executed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, not_found
from aifp.core.objectstore import ObjectStore
from aifp.iam.policy import ProjectPermission
from aifp.knowledge import documents
from aifp.knowledge import service as knowledge
from aifp.projects.service import load_access, require

router = APIRouter(tags=["knowledge"])
TITLES = dict(documents.DOCUMENTS)


class KnowledgeDocumentOut(BaseModel):
    name: str = Field(description="File name under .ai-factory/knowledge/, e.g. DESIGN_SYSTEM.md")
    title: str
    bytes: int


class KnowledgeOut(BaseModel):
    status: Literal["ready", "pending", "failed", "unavailable"]
    reason: str | None = None
    retry_at: datetime | None = Field(
        default=None, description="failed: when asking again queues a new build"
    )
    commit_sha: str | None = None
    version_no: int | None = None
    generated_at: datetime | None = None
    documents: list[KnowledgeDocumentOut] = Field(default_factory=list)
    summary: dict[str, Any] = Field(
        default_factory=dict,
        description="stack, languages, kind, files, modules, endpoints, tables, components, "
        "tokens, databases, services, detailed_model",
    )


async def _current(db: DbDep, project_id: UUID) -> tuple[str, int] | None:
    row = (
        await db.execute(
            text(
                "SELECT v.commit_sha, v.version_no FROM projects p JOIN project_versions v "
                "ON v.id = p.current_version_id WHERE p.id = :p"
            ),
            {"p": project_id},
        )
    ).one_or_none()
    return (str(row.commit_sha).strip(), int(row.version_no)) if row else None


@router.get("/projects/{project_id}/knowledge", response_model=KnowledgeOut)
async def get_knowledge(
    project_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> KnowledgeOut:
    store: ObjectStore = request.app.state.object_store
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW_CODE)
        org_id = access.project.organization_id
        current = await _current(db, project_id)
        if current is None:
            return KnowledgeOut(
                status="unavailable",
                reason="The knowledge base is built from the project's code; it has none yet",
            )
        commit, version_no = current
        built = await knowledge.stored(store, org_id, project_id, commit)
        if built is None:
            failed = await knowledge.failure(db, project_id, commit)
            if failed is not None:
                return KnowledgeOut(
                    status="failed",
                    reason=failed.reason,
                    retry_at=failed.retry_at,
                    commit_sha=commit,
                    version_no=version_no,
                )
            await knowledge.request(db, org_id, project_id, commit)
            return KnowledgeOut(status="pending", commit_sha=commit, version_no=version_no)
    docs: dict[str, str] = built.get("documents") or {}
    return KnowledgeOut(
        status="ready",
        commit_sha=commit,
        version_no=version_no,
        generated_at=built.get("generated_at"),
        documents=[
            KnowledgeDocumentOut(name=name, title=title, bytes=len(docs[name].encode("utf-8")))
            for name, title in documents.DOCUMENTS
            if name in docs
        ],
        summary=built.get("summary") or {},
    )


@router.get(
    "/projects/{project_id}/knowledge/{name}",
    response_class=Response,
    responses={200: {"content": {"text/markdown": {}}, "description": "The document"}},
)
async def get_knowledge_document(
    project_id: UUID, name: str, request: Request, db: DbDep, principal: PrincipalDep
) -> Response:
    store: ObjectStore = request.app.state.object_store
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW_CODE)
        if name not in TITLES:
            raise not_found()
        current = await _current(db, project_id)
        if current is None:
            raise conflict(
                "The project has no code yet, so it has no knowledge base",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        org_id = access.project.organization_id
        built = await knowledge.stored(store, org_id, project_id, current[0])
        if built is None:
            failed = await knowledge.failure(db, project_id, current[0])
            if failed is not None:
                raise conflict(failed.reason, ProblemCode.PRECONDITION_FAILED)
            await knowledge.request(db, org_id, project_id, current[0])
            raise conflict(
                "The knowledge base is being built; ask again shortly",
                ProblemCode.PRECONDITION_FAILED,
            )
    body = (built.get("documents") or {}).get(name)
    if body is None:
        raise not_found()
    return Response(
        content=body.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Cache-Control": "private, max-age=60", "X-Content-Type-Options": "nosniff"},
    )
