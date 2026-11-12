"""Files, search, diffs and commits of a project (13 §2.15). Read-only; ``project:view_code``.

**Ref grammar** (``ref``, default ``head``): ``head`` (the project's main branch), ``baseline``,
``v<version_no>`` (a checkpoint), ``run:<run_no>`` (a run branch head) or a 40-hex commit SHA.
An unknown ref, or a project with no repository yet, is ``404``.

- ``GET /files``: the tree under ``path``, ``depth`` levels deep (≤ 5, ≤ 5,000 entries).
- ``GET /files/content``: a text file up to 2 MiB (``truncated`` beyond; binary files have
  ``content: null``). ``ETag`` is the blob id.
- ``GET /files/raw``: the bytes as an attachment, never rendered on the app's origin.
- ``GET /files/search``: ``mode=text`` (fixed string, ``git grep``) or ``mode=path``.
- ``GET /files/diff``: two refs compared, in the format of the task diff.
- ``GET /files/status``: what changed in ``ref`` since ``base`` (default: the checkpoint before
  the latest one, or nothing when there is none).
- ``GET /commits``: history of ``ref`` with the agents' trailers.

**Deployment.** These routes exist only where the API can read the workspaces
(``AIFP_API_WORKSPACE_ACCESS``): local development and CI. The production topology gives the API
no workspace volume (12 §3); there the routes are absent and clients see that in the OpenAPI
document. Reads use git plumbing on stored objects only (``aifp.workspace.reader``).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal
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
from aifp.workspace.service import WorkspaceError, WorkspaceService

router = APIRouter(tags=["files"])

RefQuery = Annotated[str, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9:_.-]+$")]
PathQuery = Annotated[str | None, Query(max_length=1024)]
MAX_PATCH_BYTES = 1024 * 1024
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


class _Repo:
    """The caller's project repository, once access is checked."""

    def __init__(self, workspace: WorkspaceService, org_id: UUID, project_id: UUID) -> None:
        self.workspace = workspace
        self.org_id = org_id
        self.project_id = project_id
        self.dir = workspace.repo_dir(org_id, project_id)


def _workspace(request: Request) -> WorkspaceService:
    workspace: WorkspaceService | None = getattr(request.app.state, "workspace", None)
    if workspace is None:  # the router is not mounted without it; a guard for misconfiguration
        raise problem(ProblemCode.SERVICE_UNAVAILABLE, 503, "File access is not enabled here")
    return workspace


async def _open(
    request: Request, db: DbDep, user_id: UUID, project_id: UUID, ref: str
) -> tuple[_Repo, str]:
    """Check access and resolve ``ref`` to a commit of the project's repository."""
    workspace = _workspace(request)
    async with tenant_transaction(db, user_id=user_id):
        access = await load_access(db, user_id=user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW_CODE)
        repo = _Repo(workspace, access.project.organization_id, project_id)
        version = _VERSION.fullmatch(ref)
        stored: str | None = None
        if version:
            stored = await db.scalar(
                text(
                    "SELECT commit_sha FROM project_versions "
                    "WHERE project_id = :p AND version_no = :n"
                ),
                {"p": project_id, "n": int(version.group(1))},
            )
            if stored is None:
                raise not_found()
    if not repo.dir.is_dir():
        raise not_found()
    run = _RUN.fullmatch(ref)
    if stored is not None:
        target = stored.strip()
    elif ref == "head":
        target = "refs/heads/main"
    elif ref == "baseline":
        target = "refs/tags/aif/baseline"
    elif run:
        target = f"refs/heads/aif/run/{int(run.group(1))}"
    elif reader.is_sha(ref):
        target = ref
    else:
        raise not_found()
    commit = await workspace.rev_parse(repo.dir, target)
    if commit is None:
        raise not_found()
    return repo, commit


def _path(path: str | None) -> str:
    try:
        return reader.clean_path(path)
    except reader.InvalidPathError:
        raise field_error("path", "Not a repository-relative path", "invalid_path") from None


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
    repo, commit = await _open(request, db, principal.user_id, project_id, ref)
    clean = _path(path)
    tree = await repo.workspace.tree(repo.org_id, repo.project_id, commit)
    found = reader.listing(tree, clean, depth)
    if not found.found:
        raise not_found()
    return FileTreeOut(
        ref=ref,
        commit_sha=commit,
        path=clean,
        entries=[
            FileEntryOut(
                path=e.path,
                type="dir" if e.type == "dir" else "file",
                size=e.size,
                language=language_of(e.path) if e.type == "file" else None,
            )
            for e in found.entries
        ],
        truncated=found.truncated,
    )


async def _blob(repo: _Repo, commit: str, path: str) -> tuple[str, int, bytes]:
    tree = await repo.workspace.tree(repo.org_id, repo.project_id, commit)
    item = reader.find_file(tree, path)
    if item is None:
        raise not_found()
    if item.size > reader.MAX_RAW_BYTES:
        raise problem(ProblemCode.PAYLOAD_TOO_LARGE, 413, "The file is too large to serve")
    blobs = await repo.workspace.read_blobs(repo.org_id, repo.project_id, [item.blob])
    if item.blob not in blobs:
        raise not_found()
    return item.blob, item.size, blobs[item.blob]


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
    repo, commit = await _open(request, db, principal.user_id, project_id, ref)
    clean = _path(path)
    if not clean:
        raise field_error("path", "A file path is required", "invalid_path")
    blob, size, data = await _blob(repo, commit, clean)
    binary = reader.is_binary(data)
    cut = len(data) > reader.MAX_CONTENT_BYTES
    content = None
    if not binary:
        content = data[: reader.MAX_CONTENT_BYTES].decode("utf-8", "replace")
    response.headers["ETag"] = f'"{blob}"'
    return FileContentOut(
        path=clean,
        ref=ref,
        commit_sha=commit,
        blob_sha=blob,
        size=size,
        language=language_of(clean),
        binary=binary,
        content=content,
        truncated=cut and not binary,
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
    repo, commit = await _open(request, db, principal.user_id, project_id, ref)
    clean = _path(path)
    if not clean:
        raise field_error("path", "A file path is required", "invalid_path")
    blob, _, data = await _blob(repo, commit, clean)
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={
            # Generated code is untrusted: never rendered on the app's origin (09 SC-36).
            "Content-Disposition": content_disposition(clean.rsplit("/", 1)[-1]),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-store",
            "ETag": f'"{blob}"',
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
    repo, commit = await _open(request, db, principal.user_id, project_id, ref)
    prefix = _path(path_prefix)
    if mode == "path":
        tree = await repo.workspace.tree(repo.org_id, repo.project_id, commit)
        hits, more = reader.search_paths(tree, q, prefix, limit)
    else:
        try:
            hits, more = await reader.search_text(
                repo.workspace, repo.org_id, repo.project_id, commit, q, prefix, limit
            )
        except WorkspaceError:
            raise problem(ProblemCode.SERVICE_UNAVAILABLE, 503, "The search failed") from None
    return SearchOut(
        ref=ref,
        commit_sha=commit,
        mode=mode,
        items=[SearchHitOut(path=h.path, line=h.line, preview=h.preview) for h in hits],
        truncated=more,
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
    repo, new = await _open(request, db, principal.user_id, project_id, to)
    _, old = await _open(request, db, principal.user_id, project_id, from_)
    clean = _path(path)
    body = await repo.workspace.diff(
        repo.org_id, repo.project_id, old, new, (clean,) if clean else ()
    )
    cut = len(body.encode("utf-8")) > MAX_PATCH_BYTES
    if cut:
        body = body.encode("utf-8")[:MAX_PATCH_BYTES].decode("utf-8", "ignore")
    parsed = patches.parse(body, cut=cut)
    unified = format == "unified"
    return FileDiffOut(
        from_=RefOut(ref=from_, commit_sha=old),
        to=RefOut(ref=to, commit_sha=new),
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
    repo, commit = await _open(request, db, principal.user_id, project_id, ref)
    base_ref = base
    base_commit: str | None = None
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
    if base_ref is not None:
        _, base_commit = await _open(request, db, principal.user_id, project_id, base_ref)
    found = await reader.changes(
        repo.workspace, repo.org_id, repo.project_id, base_commit or reader.EMPTY_TREE, commit
    )
    return FileStatusOut(
        ref=ref,
        commit_sha=commit,
        base_ref=base_ref,
        base_commit_sha=base_commit,
        items=[
            FileStatusItem(path=c.path, status=c.status)  # type: ignore[arg-type]
            for c in found[: reader.MAX_STATUS]
        ],
        truncated=len(found) > reader.MAX_STATUS,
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
    repo, commit = await _open(request, db, principal.user_id, project_id, ref)
    found = await reader.history(
        repo.workspace, repo.org_id, repo.project_id, commit, path=_path(path), limit=limit
    )
    return CommitListOut(
        ref=ref,
        items=[
            CommitOut(
                sha=c.sha,
                message=c.message,
                author_kind=_author_kind(c.author_name),
                author_name=c.author_name,
                task_id=c.task_id,
                agent_execution_id=c.agent_execution_id,
                created_at=datetime.fromisoformat(c.created_at),
            )
            for c in found
        ],
    )
