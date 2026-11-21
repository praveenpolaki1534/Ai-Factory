"""/api/v1/orgs/{org_id}/playbooks: an organization's own agent playbooks (FR-PLG-05, P10 slice 3).

- ``GET`` (``org:view``): every version, newest first per ``(role, name)``; ``?role=`` narrows.
- ``POST`` (``org:manage_settings``) ``{role, name, content}`` → ``201``: a new version, scanned
  for prompt injection at once. ``status`` is ``blocked`` (a critical finding) or ``scanned``;
  ``scan`` holds the verdict and findings.
- ``POST /{playbook_id}/activate`` ``{acknowledge_warnings}``: what the role's agents are given
  from now on; the version active for the same ``(role, name)`` is retired. ``409`` for a blocked
  or retired version, ``422`` for one with warnings not acknowledged.
- ``POST /{playbook_id}/retire``: switched off.

See :mod:`aifp.agents.org_playbooks`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from aifp.agents import org_playbooks
from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction

router = APIRouter(prefix="/orgs/{org_id}/playbooks", tags=["playbooks"])


class PlaybookIn(RequestModel):
    role: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")]
    name: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
    content: Annotated[str, Field(min_length=1, max_length=org_playbooks.MAX_CHARS)]


class ActivateIn(RequestModel):
    acknowledge_warnings: bool = False


class PlaybookOut(BaseModel):
    id: UUID
    role: str
    name: str
    version: int
    content: str
    sha256: str
    status: Literal["scanned", "blocked", "active", "retired"]
    scan: dict[str, Any]
    created_by: UUID | None
    created_at: datetime
    activated_by: UUID | None
    activated_at: datetime | None
    retired_at: datetime | None


class PlaybookListOut(BaseModel):
    items: list[PlaybookOut]


def _out(playbook: org_playbooks.OrgPlaybook) -> PlaybookOut:
    return PlaybookOut.model_validate(
        {k: getattr(playbook, k) for k in org_playbooks.OrgPlaybook.__slots__}
    )


@router.get("", response_model=PlaybookListOut)
async def list_playbooks(
    org_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    role: Annotated[str | None, Query(max_length=63)] = None,
) -> PlaybookListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        found = await org_playbooks.list_playbooks(
            db, user_id=principal.user_id, org_id=org_id, role=role
        )
        return PlaybookListOut(items=[_out(p) for p in found])


@router.post("", response_model=PlaybookOut, status_code=status.HTTP_201_CREATED)
async def create_playbook(
    org_id: UUID, body: PlaybookIn, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> PlaybookOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        created = await org_playbooks.create(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            role=body.role,
            name=body.name,
            content=body.content,
            meta=meta,
        )
        return _out(created)


@router.post("/{playbook_id}/activate", response_model=PlaybookOut)
async def activate_playbook(
    org_id: UUID,
    playbook_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    body: ActivateIn | None = None,
) -> PlaybookOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        active = await org_playbooks.activate(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            playbook_id=playbook_id,
            acknowledge_warnings=bool(body and body.acknowledge_warnings),
            meta=meta,
        )
        return _out(active)


@router.post("/{playbook_id}/retire", response_model=PlaybookOut)
async def retire_playbook(
    org_id: UUID, playbook_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> PlaybookOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        retired = await org_playbooks.retire(
            db, user_id=principal.user_id, org_id=org_id, playbook_id=playbook_id, meta=meta
        )
        return _out(retired)
