"""Files, search, diffs and commits of a project (13 §2.15). Read-only; ``project:view_code``.

**Ref grammar** (``ref``, default ``head``): ``head`` (the project's main branch), ``baseline``,
``v<version_no>`` (a checkpoint), ``run:<run_no>`` (a run branch head) or a 40-hex commit SHA.
An unknown ref, or a project with no repository yet, is ``404``. ``empty`` (no files at all)
is accepted only as what a diff or a status is compared with: ``from`` of ``/files/diff`` and
``base`` of ``/files/status``.

- ``GET /files``: the tree under ``path``, ``depth`` levels deep (≤ 5, ≤ 5,000 entries).
- ``GET /files/content``: a text file up to 2 MiB (``truncated`` beyond; binary files have
  ``content: null``). ``ETag`` is the blob id.
- ``GET /files/raw``: the bytes as an attachment, never rendered on the app's origin.
- ``GET /files/search``: ``mode=text`` (fixed string, ``git grep``) or ``mode=path``.
- ``GET /files/diff``: two refs compared, in the format of the task diff.
- ``GET /files/status``: what changed in ``ref`` since ``base`` (default: the checkpoint before
  the latest one, or nothing when there is none).
- ``GET /commits``: history of ``ref`` with the agents' trailers.

**Deployment** (``AIFP_API_WORKSPACE_ACCESS``). In local development and CI the API reads the
workspaces itself. The production topology gives the API no workspace volume (12 §3): there each
read is handed to a worker and the answer comes back through the database
(``aifp.workspace.remote``), which adds up to about a second and limits ``/files/raw`` to 8 MiB.
With ``none`` the routes are absent and clients see that in the OpenAPI document. Both paths
run the same operations (``aifp.workspace.views``): git plumbing on stored objects only.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.v1.run_views import DiffFile, DiffStats, _diff_files
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, field_error, not_found, problem
from aifp.core.objectstore import content_disposition
from aifp.iam.policy import ProjectPermission
from aifp.indexing.extract import language_of
from aifp.projects.service import load_access, require
from aifp.workspace import patches, reader
from aifp.workspace.remote import LocalReads, Reads
from aifp.workspace.service import WorkspaceService
from aifp.workspace.views import Op, ReadError

router = APIRouter(tags=["files"])

RefQuery = Annotated[str, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9:_.-]+$")]
PathQuery = Annotated[str | None, Query(max_length=1024)]
_VERSION = re.compile(r"^v(\d{1,9})$")
_RUN = re.compile(r"^run:(\d{1,9})$")


class RefOut(BaseModel):
    ref: str
    commit_sha: str


class FileEntryOut(BaseModel):
    path: str
    type: Literal["file", "dir"]
    size: int | None = None
    language: str | None = None


class FileTreeOut(BaseModel):
    ref: str
    commit_sha: str
    path: str
    entries: list[FileEntryOut]
    truncated: bool


class FileContentOut(BaseModel):
    path: str
    ref: str
    commit_sha: str
    blob_sha: str
    size: int
    language: str | None
    binary: bool
    content: str | None
    truncated: bool


class SearchHitOut(BaseModel):
    path: str
    line: int | None
    preview: str | None


class SearchOut(BaseModel):
    ref: str
    commit_sha: str
    mode: Literal["text", "path"]
    items: list[SearchHitOut]
    truncated: bool


class FileDiffOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: RefOut = Field(alias="from")
    to: RefOut
    format: Literal["structured", "unified"]
    stats: DiffStats
    files: list[DiffFile]
    patch: str | None
    truncated: bool


class FileStatusItem(BaseModel):
    path: str
    status: Literal["added", "modified", "deleted"]


class FileStatusOut(BaseModel):
    ref: str
    commit_sha: str
    base_ref: str | None
    base_commit_sha: str | None
    items: list[FileStatusItem]
    truncated: bool


class CommitOut(BaseModel):
    sha: str
    message: str
    author_kind: Literal["agent", "platform", "user"]
    author_name: str
    task_id: str | None
    agent_execution_id: str | None
    created_at: datetime


class CommitListOut(BaseModel):
    ref: str
    items: list[CommitOut]


def _reads(request: Request) -> Reads:
    state = request.app.state
    reads: Reads | None = getattr(state, "workspace_reads", None)
    if reads is not None:
        return reads
    workspace: WorkspaceService | None = getattr(state, "workspace", None)
    if workspace is None:  # the router is not mounted without either; a guard
        raise problem(ProblemCode.SERVICE_UNAVAILABLE, 503, "File access is not enabled here")
    return LocalReads(workspace)


class _Repo:
    """The caller's project repository, once access is checked: every read goes through it."""

    def __init__(self, reads: Reads, org_id: UUID, project_id: UUID) -> None:
        self.reads = reads
        self.org_id = org_id
        self.project_id = project_id

    async def read(self, op: Op, **params: Any) -> tuple[dict[str, Any], bytes | None]:
        try:
            return await self.reads.read(self.org_id, self.project_id, op, params)
        except ReadError as exc:
            if exc.code == "not_found":
                raise not_found() from None
            if exc.code == "too_large":
                raise problem(
                    ProblemCode.PAYLOAD_TOO_LARGE, 413, "The file is too large to serve"
                ) from None
            raise problem(
                ProblemCode.SERVICE_UNAVAILABLE, 503, "The repository could not be read"
            ) from None


async def _open(
    request: Request, db: DbDep, user_id: UUID, project_id: UUID, *refs: str
) -> tuple[_Repo, list[str]]:
    """Check access and turn each ``ref`` into a git target (a ref name or a commit id). Whether
    the target exists is known only where the repository is: the read answers ``404``."""
    reads = _reads(request)
    targets: list[str] = []
    async with tenant_transaction(db, user_id=user_id):
        access = await load_access(db, user_id=user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW_CODE)
        repo = _Repo(reads, access.project.organization_id, project_id)
        for ref in refs:
            version = _VERSION.fullmatch(ref)
            run = _RUN.fullmatch(ref)
            if version:
                stored: str | None = await db.scalar(
                    text(
                        "SELECT commit_sha FROM project_versions "
                        "WHERE project_id = :p AND version_no = :n"
                    ),
                    {"p": project_id, "n": int(version.group(1))},
                )
                if stored is None:
                    raise not_found()
                targets.append(stored.strip())
            elif ref == "head":
                targets.append("refs/heads/main")
            elif ref == "baseline":
                targets.append("refs/tags/aif/baseline")
            elif ref == "empty":
                # Only a base: as the thing to read it is not a commit, and the read is 404.
                targets.append(reader.EMPTY_TREE)
            elif run:
                targets.append(f"refs/heads/aif/run/{int(run.group(1))}")
            elif reader.is_sha(ref):
                targets.append(ref)
            else:
                raise not_found()
    return repo, targets


def _path(path: str | None) -> str:
    try:
        return reader.clean_path(path)
    except reader.InvalidPathError:
        raise field_error("path", "Not a repository-relative path", "invalid_path") from None


def _file_path(path: str) -> str:
    clean = _path(path)
    if not clean:
        raise field_error("path", "A file path is required", "invalid_path")
    return clean


@router.get("/projects/{project_id}/files", response_model=FileTreeOut)
async def file_tree(
    project_id: UUID,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    ref: RefQuery = "head",
    path: PathQuery = None,
    depth: Annotated[int, Query(ge=1, le=reader.MAX_DEPTH)] = 1,
) -> FileTreeOut:
    clean = _path(path)
    repo, [target] = await _open(request, db, principal.user_id, project_id, ref)
    found, _ = await repo.read("tree", target=target, path=clean, depth=depth)
    return FileTreeOut(
        ref=ref,
        commit_sha=found["commit"],
        path=clean,
        entries=[
            FileEntryOut(
                path=e["path"],
                type="dir" if e["type"] == "dir" else "file",
                size=e["size"],
                language=language_of(e["path"]) if e["type"] == "file" else None,
            )
            for e in found["entries"]
        ],
        truncated=found["truncated"],
    )


@router.get("/projects/{project_id}/files/content", response_model=FileContentOut)
async def file_content(
    project_id: UUID,
    request: Request,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    path: Annotated[str, Query(min_length=1, max_length=1024)],
    ref: RefQuery = "head",
) -> FileContentOut:
    clean = _file_path(path)
    repo, [target] = await _open(request, db, principal.user_id, project_id, ref)
    found, data = await repo.read(
        "blob", target=target, path=clean, max_bytes=reader.MAX_CONTENT_BYTES, truncate=True
    )
    binary = bool(found["binary"])
    response.headers["ETag"] = f'"{found["blob"]}"'
    return FileContentOut(
        path=clean,
        ref=ref,
        commit_sha=found["commit"],
        blob_sha=found["blob"],
        size=found["size"],
        language=language_of(clean),
        binary=binary,
        content=None if binary else (data or b"").decode("utf-8", "replace"),
        truncated=found["size"] > reader.MAX_CONTENT_BYTES and not binary,
    )


@router.get("/projects/{project_id}/files/raw", response_model=None)
async def file_raw(
    project_id: UUID,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    path: Annotated[str, Query(min_length=1, max_length=1024)],
    ref: RefQuery = "head",
) -> Response:
    clean = _file_path(path)
    repo, [target] = await _open(request, db, principal.user_id, project_id, ref)
    found, data = await repo.read(
        "blob", target=target, path=clean, max_bytes=repo.reads.max_raw_bytes
    )
    return Response(
        content=data or b"",
        media_type="application/octet-stream",
        headers={
            # Generated code is untrusted: never rendered on the app's origin (09 SC-36).
            "Content-Disposition": content_disposition(clean.rsplit("/", 1)[-1]),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-store",
            "ETag": f'"{found["blob"]}"',
        },
    )


@router.get("/projects/{project_id}/files/search", response_model=SearchOut)
async def file_search(
    project_id: UUID,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    q: Annotated[str, Query(min_length=2, max_length=200)],
    mode: Literal["text", "path"] = "text",
    ref: RefQuery = "head",
    path_prefix: PathQuery = None,
    limit: Annotated[int, Query(ge=1, le=reader.MAX_HITS)] = 100,
) -> SearchOut:
    prefix = _path(path_prefix)
    repo, [target] = await _open(request, db, principal.user_id, project_id, ref)
    found, _ = await repo.read("search", target=target, path=prefix, q=q, mode=mode, limit=limit)
    return SearchOut(
        ref=ref,
        commit_sha=found["commit"],
        mode=mode,
        items=[SearchHitOut(**hit) for hit in found["items"]],
        truncated=found["truncated"],
    )


@router.get(
    "/projects/{project_id}/files/diff", response_model=FileDiffOut, response_model_by_alias=True
)
async def file_diff(
    project_id: UUID,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    to: RefQuery = "head",
    from_: Annotated[
        str, Query(alias="from", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9:_.-]+$")
    ] = "baseline",
    path: PathQuery = None,
    format: Literal["structured", "unified"] = "structured",
) -> FileDiffOut:
    clean = _path(path)
    repo, [new, old] = await _open(request, db, principal.user_id, project_id, to, from_)
    found, _ = await repo.read("diff", target=new, base_target=old, path=clean)
    body: str = found["patch"]
    parsed = patches.parse(body, cut=bool(found["cut"]))
    unified = format == "unified"
    return FileDiffOut(
        from_=RefOut(ref=from_, commit_sha=found["base_commit"]),
        to=RefOut(ref=to, commit_sha=found["commit"]),
        format=format,
        stats=DiffStats(
            files_changed=parsed.files_changed,
            insertions=parsed.insertions,
            deletions=parsed.deletions,
        ),
        files=[] if unified else _diff_files(parsed),
        patch=body if unified else None,
        truncated=parsed.truncated,
    )


@router.get("/projects/{project_id}/files/status", response_model=FileStatusOut)
async def file_status(
    project_id: UUID,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    ref: RefQuery = "head",
    base: Annotated[
        str | None, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9:_.-]+$")
    ] = None,
) -> FileStatusOut:
    repo, [target] = await _open(request, db, principal.user_id, project_id, ref)
    base_ref = base
    if base_ref is None:
        # The checkpoint before the latest one: what the last validated step changed.
        async with tenant_transaction(db, user_id=principal.user_id):
            previous = await db.scalar(
                text(
                    "SELECT version_no FROM project_versions WHERE project_id = :p "
                    "ORDER BY version_no DESC OFFSET 1 LIMIT 1"
                ),
                {"p": project_id},
            )
        base_ref = f"v{previous}" if previous is not None else None
    base_target: str | None = None
    if base_ref is not None:
        _, [base_target] = await _open(request, db, principal.user_id, project_id, base_ref)
    found, _ = await repo.read("status", target=target, base_target=base_target)
    return FileStatusOut(
        ref=ref,
        commit_sha=found["commit"],
        base_ref=base_ref,
        base_commit_sha=found["base_commit"],
        items=[FileStatusItem(**item) for item in found["items"]],
        truncated=found["truncated"],
    )


def _author_kind(name: str) -> Literal["agent", "platform", "user"]:
    if name in {"AI Factory", "AI Factory workspace"}:
        return "platform"
    return "agent" if name.startswith("AI Factory ") else "user"


@router.get("/projects/{project_id}/commits", response_model=CommitListOut)
async def commits(
    project_id: UUID,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    ref: RefQuery = "head",
    path: PathQuery = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> CommitListOut:
    clean = _path(path)
    repo, [target] = await _open(request, db, principal.user_id, project_id, ref)
    found, _ = await repo.read("commits", target=target, path=clean, limit=limit)
    return CommitListOut(
        ref=ref,
        items=[
            CommitOut(
                sha=c["sha"],
                message=c["message"],
                author_kind=_author_kind(c["author_name"]),
                author_name=c["author_name"],
                task_id=c["task_id"],
                agent_execution_id=c["agent_execution_id"],
                created_at=datetime.fromisoformat(c["created_at"]),
            )
            for c in found["items"]
        ],
    )
