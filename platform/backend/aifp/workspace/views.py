"""The read operations behind the file endpoints (13 §2.15), as data in and data out.

``read(workspace, org, project, op, params)`` runs one operation on a project repository and
returns a JSON-serializable result, plus the bytes of a file for ``blob``. The api calls it
directly where it can read the workspaces, and through the worker where it cannot
(``aifp.workspace.remote``): both paths run exactly this code.

The caller has checked access and turned the client's ref into a git target (a full ref name or
a commit id). Paths are already cleaned (``reader.clean_path``). Nothing here trusts ``params``
beyond that: sizes and counts are capped again.
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from aifp.workspace import reader
from aifp.workspace.service import WorkspaceError, WorkspaceService

Op = Literal["tree", "blob", "search", "diff", "status", "commits"]
OPS: frozenset[str] = frozenset({"tree", "blob", "search", "diff", "status", "commits"})
ErrorCode = Literal["not_found", "too_large", "unavailable"]
MAX_PATCH_BYTES = 1024 * 1024
Result = tuple[dict[str, Any], bytes | None]


class ReadError(Exception):
    """An operation that cannot answer: the ref or path does not exist, the file is too large,
    or the repository could not be read."""

    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code: ErrorCode = code


async def _commit(workspace: WorkspaceService, org: UUID, project: UUID, target: object) -> str:
    repo = workspace.repo_dir(org, project)
    if not isinstance(target, str) or not target or target.startswith("-") or not repo.is_dir():
        raise ReadError("not_found")
    commit = await workspace.rev_parse(repo, target)
    if commit is None:
        raise ReadError("not_found")
    return commit


def _int(value: object, default: int, most: int) -> int:
    return max(1, min(value, most)) if isinstance(value, int) else default


async def read(
    workspace: WorkspaceService, org: UUID, project: UUID, op: str, params: dict[str, Any]
) -> Result:
    if op not in OPS:
        raise ReadError("not_found")
    try:
        commit = await _commit(workspace, org, project, params.get("target"))
        path = str(params.get("path") or "")
        if op == "tree":
            return await _tree(workspace, org, project, commit, path, params), None
        if op == "blob":
            return await _blob(workspace, org, project, commit, path, params)
        if op == "search":
            return await _search(workspace, org, project, commit, path, params), None
        if op == "commits":
            limit = _int(params.get("limit"), 50, 200)
            found = await reader.history(workspace, org, project, commit, path=path, limit=limit)
            items = [
                {
                    "sha": c.sha,
                    "message": c.message,
                    "author_name": c.author_name,
                    "task_id": c.task_id,
                    "agent_execution_id": c.agent_execution_id,
                    "created_at": c.created_at,
                }
                for c in found
            ]
            return {"commit": commit, "items": items}, None
        base: str | None = None
        if params.get("base_target") == reader.EMPTY_TREE:
            base = reader.EMPTY_TREE  # compared with nothing: every file is an addition
        elif params.get("base_target") is not None:
            base = await _commit(workspace, org, project, params["base_target"])
        if op == "diff":
            if base is None:
                raise ReadError("not_found")
            body = await workspace.diff(org, project, base, commit, (path,) if path else ())
            raw = body.encode("utf-8")
            cut = len(raw) > MAX_PATCH_BYTES
            if cut:
                body = raw[:MAX_PATCH_BYTES].decode("utf-8", "ignore")
            return {"commit": commit, "base_commit": base, "patch": body, "cut": cut}, None
        old = base or reader.EMPTY_TREE
        changed = await reader.changes(workspace, org, project, old, commit)
        result: dict[str, Any] = {
            "commit": commit,
            "base_commit": base,
            "items": [{"path": c.path, "status": c.status} for c in changed[: reader.MAX_STATUS]],
            "truncated": len(changed) > reader.MAX_STATUS,
        }
        if params.get("stats"):  # a comparison of two versions: line counts too
            counts = await reader.line_counts(workspace, org, project, old, commit)
            for item in result["items"]:
                added, removed = counts.get(item["path"], (None, None))
                item["additions"], item["deletions"] = added, removed
            result["stats"] = {
                "files_changed": len(changed),
                "insertions": sum(a for a, _ in counts.values()),
                "deletions": sum(d for _, d in counts.values()),
            }
        return result, None
    except WorkspaceError:
        raise ReadError("unavailable") from None


async def _tree(
    workspace: WorkspaceService,
    org: UUID,
    project: UUID,
    commit: str,
    path: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    tree = await workspace.tree(org, project, commit)
    found = reader.listing(tree, path, _int(params.get("depth"), 1, reader.MAX_DEPTH))
    if not found.found:
        raise ReadError("not_found")
    return {
        "commit": commit,
        "entries": [{"path": e.path, "type": e.type, "size": e.size} for e in found.entries],
        "truncated": found.truncated,
    }


async def _blob(
    workspace: WorkspaceService,
    org: UUID,
    project: UUID,
    commit: str,
    path: str,
    params: dict[str, Any],
) -> Result:
    """A file's bytes. ``max_bytes`` is the most the caller takes: beyond it the file is refused,
    or cut when ``truncate`` is set (the text view shows the beginning of a large file)."""
    tree = await workspace.tree(org, project, commit)
    item = reader.find_file(tree, path)
    if item is None:
        raise ReadError("not_found")
    most = _int(params.get("max_bytes"), reader.MAX_CONTENT_BYTES, reader.MAX_RAW_BYTES)
    if item.size > reader.MAX_RAW_BYTES or (item.size > most and not params.get("truncate")):
        raise ReadError("too_large")
    blobs = await workspace.read_blobs(org, project, [item.blob])
    if item.blob not in blobs:
        raise ReadError("not_found")
    data = blobs[item.blob]
    result = {
        "commit": commit,
        "blob": item.blob,
        "size": item.size,
        "binary": reader.is_binary(data),
    }
    return result, data[:most]


async def _search(
    workspace: WorkspaceService,
    org: UUID,
    project: UUID,
    commit: str,
    prefix: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    query = str(params.get("q") or "")
    limit = _int(params.get("limit"), 100, reader.MAX_HITS)
    if params.get("mode") == "path":
        tree = await workspace.tree(org, project, commit)
        hits, more = reader.search_paths(tree, query, prefix, limit)
    else:
        hits, more = await reader.search_text(workspace, org, project, commit, query, prefix, limit)
    return {
        "commit": commit,
        "items": [{"path": h.path, "line": h.line, "preview": h.preview} for h in hits],
        "truncated": more,
    }
