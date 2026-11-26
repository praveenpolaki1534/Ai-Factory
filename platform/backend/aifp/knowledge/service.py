"""The knowledge base, built once per commit by a worker job and kept in the object store.

Like the scorecard (:mod:`aifp.scorecard.service`): the api asks for the knowledge base of the
project's current version; the stored one is returned when it exists, else a
``knowledge_build`` job is queued. A commit's code never changes, so its knowledge base is built
once per :data:`VERSION` of the generator.

- :func:`build`: the commit's files written to a temporary directory (no checkout), then
  discovery, the AppModel and its reports, the UI scan, the module graph and (without an
  AppModel) the declared routes, rendered into the nine documents and the memory summaries.
- :func:`remember`: the summaries become ``project_summary``, ``architecture_summary`` and
  ``convention`` memory (14 §4), which the planner and every agent read. A memory another writer
  owns (the architect's architecture summary, say) is never replaced.
- :func:`files`: the documents as ``.ai-factory/knowledge/*.md`` for a run branch.

``.env`` files are never read; example environment files give names only.
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.analysis import reports, repository
from aifp.analysis.extract import analyse
from aifp.context import memory
from aifp.context.memory import MemoryKind
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import ObjectStore, project_key
from aifp.jobs.queue import DeadJob, Job, enqueue
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.knowledge import apimap, discovery, documents, endpoints, frontend, logic, modules
from aifp.workspace.projection import PROJECTION_DIR
from aifp.workspace.service import TreeFile, WorkspaceError, WorkspaceService

log = structlog.get_logger(__name__)

# 2 (E3): component props and examples, frontend-to-backend links, workflows and role checks,
# the index and what changed since the previous version.
# 3 (E15): props for up to 400 components, the others listed with theirs.
VERSION = 3
PREVIOUS_LOOKBACK = 5
NAVIGATION_RANK = ("Shell", "Sidebar", "SideBar", "Navbar", "Navigation", "Nav", "Menu", "Layout")
# A CamelCase word of the name (AppShell, NavItem), not part of one (Navbar's "Nav").
NAVIGATION = re.compile(r"(" + "|".join(NAVIGATION_RANK) + r")(?![a-z])")
KNOWLEDGE_JOB = "knowledge_build"
# A build whose deliveries ran out is not queued again by every page that asks (the page
# polls): it is reported as failed, and queued again once this long has passed.
RETRY_FAILED_AFTER = timedelta(minutes=10)
DIRECTORY = f"{PROJECTION_DIR}/knowledge"
# The platform writes the knowledge base's memory: owner_role is one of the agent roles
# (05 §4.5), so the platform's own, and the source reference says it is the knowledge base's.
OWNER = "orchestrator"
SOURCE = "knowledge_base"
MAX_FILE_BYTES = 512 * 1024
MAX_STORED_BYTES = 8 * 1024 * 1024
TEXT_SUFFIXES = (
    *discovery.LANGUAGES,
    ".json",
    ".yml",
    ".yaml",
    ".toml",
    ".xml",
    ".properties",
    ".ini",
    ".cfg",
    ".gradle",
    ".csproj",
    ".sln",
    ".ejs",
    ".jinja",
    ".jinja2",
    ".twig",
    ".hbs",
    ".njk",
    ".prisma",
)
NEVER = frozenset({".env", ".env.local", ".env.production", ".env.development", ".env.test"})
MEMORY_KINDS = {
    "project_summary": MemoryKind.PROJECT_SUMMARY,
    "architecture_summary": MemoryKind.ARCHITECTURE_SUMMARY,
    "convention": MemoryKind.CONVENTION,
}


def key_for(org_id: UUID, project_id: UUID, commit: str) -> str:
    return project_key(org_id, project_id, "knowledge", f"v{VERSION}", f"{commit}.json")


def wanted(path: str, size: int) -> bool:
    """What the knowledge base reads: source, styles, templates, manifests and configuration,
    outside dependency and build directories, never a real ``.env``."""
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or size > MAX_FILE_BYTES:
        return False
    if any(p in discovery.LEFT_OUT_DIRS for p in pure.parts[:-1]):
        return False
    name = pure.name
    if name in NEVER or (name.startswith(".env.") and name not in discovery.ENV_EXAMPLES):
        return False
    return (
        name.lower().endswith(TEXT_SUFFIXES)
        or name in repository.NAMES
        or discovery.wanted(path)
        or name.startswith("Dockerfile")
    )


async def stored(
    store: ObjectStore, org_id: UUID, project_id: UUID, commit: str
) -> dict[str, Any] | None:
    """The knowledge base built for ``commit``, or None while there is none."""
    key = key_for(org_id, project_id, commit)
    if not await store.exists(key):
        return None
    try:
        data = json.loads(await store.read_head(key, MAX_STORED_BYTES))
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("version") == VERSION else None


def dedupe_key(project_id: UUID, commit: str) -> str:
    return f"knowledge:{project_id}:{commit}:v{VERSION}"


async def request(session: AsyncSession, org_id: UUID, project_id: UUID, commit: str) -> None:
    """Queue the knowledge base of ``commit`` (once: an identical job in progress is kept)."""
    await enqueue(
        session,
        job_type=KNOWLEDGE_JOB,
        payload={"project_id": str(project_id), "commit": commit},
        organization_id=org_id,
        queue="default",
        dedupe_key=dedupe_key(project_id, commit),
        priority=40,
        max_attempts=2,
    )


@dataclass(frozen=True, slots=True)
class Failure:
    """The last build of a commit's knowledge base ran out of deliveries."""

    reason: str
    retry_at: datetime


async def failure(
    session: AsyncSession, project_id: UUID, commit: str, *, now: datetime | None = None
) -> Failure | None:
    """Why the knowledge base of ``commit`` could not be built, while the failure is recent
    (:data:`RETRY_FAILED_AFTER`) and no build has replaced it; None otherwise, when a new build
    may be queued. Found in the live walkthrough: without it, a build that always fails was
    queued again on every poll of the page, which waited for it forever.

    Runs in a tenant transaction (policy ``tenant_read``)."""
    row = (
        await session.execute(
            text(
                "SELECT d.attempts, d.last_error, d.finished_at, now() AS now FROM jobs d "
                "WHERE d.job_type = :t AND d.dedupe_key = :k AND d.status = 'dead' "
                "AND NOT EXISTS (SELECT 1 FROM jobs a WHERE a.job_type = d.job_type "
                "AND a.dedupe_key = d.dedupe_key AND a.status IN ('queued', 'running')) "
                "ORDER BY d.id DESC LIMIT 1"
            ),
            {"t": KNOWLEDGE_JOB, "k": dedupe_key(project_id, commit)},
        )
    ).one_or_none()
    if row is None or row.finished_at is None:
        return None
    retry_at = row.finished_at + RETRY_FAILED_AFTER
    if retry_at <= (now or row.now):
        return None
    reason = DeadJob(int(row.attempts), row.last_error).describe()
    return Failure(reason=f"The last build stopped: {reason}.", retry_at=retry_at)


def scan(
    root: Path,
    listing: list[tuple[str, int]],
    instructions: list[dict[str, Any]],
    project: str,
    commit: str,
    generated_at: str,
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Everything the documents need, from the files written under ``root``. ``previous``: the
    knowledge base of an earlier version, to say what changed since (E3)."""

    def read(rel: str) -> str | None:
        path = root.joinpath(*PurePosixPath(rel).parts)
        try:
            return path.read_text("utf-8", errors="replace") if path.is_file() else None
        except OSError:
            return None

    found = discovery.discover(listing, read)
    analysis = analyse(root)
    built = reports.build(root, analysis, instructions)
    composer: list[str] = []
    for manifest in found.get("manifests") or []:
        if manifest.endswith("composer.json"):
            composer += [d.name for d in discovery.parse_manifest(manifest, read(manifest) or "")]
    ui = frontend.scan(root, found.get("npm") or {}, composer)
    inputs = documents.Inputs(
        project=project,
        commit=commit,
        generated_at=generated_at,
        discovery=found,
        ui=ui,
        modules=modules.graph(root, [p for p, _ in listing]),
        analysis={
            "stack": analysis.get("stack"),
            "detected": analysis.get("detected") or [],
            "app_model": analysis.get("app_model"),
        },
        reports=built,
        routes=[] if analysis.get("app_model") else endpoints.scan(root),
        logic=logic.scan(root),
    )
    inputs = replace(inputs, links=apimap.link(ui.get("api_calls") or [], inputs.endpoints))
    items = documents.index(inputs)
    if previous and previous.get("index") and previous.get("commit") != commit:
        inputs = replace(
            inputs, changes=documents.diff(previous["index"], items, str(previous["commit"]))
        )
    return {
        "version": VERSION,
        "commit": commit,
        "project": project,
        "generated_at": generated_at,
        "documents": documents.render(inputs),
        "memory": documents.memory(inputs),
        "summary": documents.summary(inputs),
        "index": items,
        "catalog": catalog(inputs),
        "previous": previous.get("commit") if previous else None,
    }


def catalog(inputs: documents.Inputs) -> dict[str, Any]:
    """What a plan's fit is read against (:mod:`aifp.knowledge.fit`): the most reused
    components with their props, the navigation components, and the risky modules."""
    components = inputs.ui.get("components") or []
    mods = inputs.modules.get("modules") or []
    # Where a new screen joins the application: its shells, sidebars, navigation and menus
    # (not every *Header), then the files that declare the routes.
    shells = sorted(
        (c for c in components if NAVIGATION.search(c["name"]) and c["used_by"] > 0),
        key=lambda c: (NAVIGATION_RANK.index(NAVIGATION.search(c["name"]).group(1)), -c["used_by"]),  # type: ignore[union-attr]
    )
    navigation = [{"name": c["name"], "path": c["path"], "kind": "layout"} for c in shells[:5]]
    navigation += [
        {"name": "Routes", "path": path, "kind": "routes"}
        for path in inputs.ui.get("route_files") or []
    ]
    return {
        "components": [
            {
                "name": c["name"],
                "path": c["path"],
                "used_by": c["used_by"],
                "shared": bool(c.get("shared")),
                "props": [p["name"] for p in c.get("props") or []],
            }
            for c in components[: frontend.CATALOG]
        ],
        "navigation": navigation[:8],
        "hubs": inputs.modules.get("hubs") or [],
        "untested": [
            m["name"]
            for m in mods
            if m["files"] >= 5 and m["tests"] == 0 and "test" not in m["name"]
        ],
    }


async def build(
    workspace: WorkspaceService,
    org_id: UUID,
    project_id: UUID,
    commit: str,
    project: str,
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The knowledge base of ``commit``. Raises :class:`WorkspaceError` when it cannot be read."""
    tree: list[TreeFile] = await workspace.tree(org_id, project_id, commit)
    instructions = await repository.instruction_files(workspace, org_id, project_id, commit)
    generated_at = datetime.now(UTC).isoformat()
    with tempfile.TemporaryDirectory(prefix="aifp-knowledge-") as tmp:
        root = Path(tmp)
        await repository.materialize(
            workspace, org_id, project_id, commit, root, want=wanted, tree=tree
        )
        listing = [(t.path, t.size) for t in tree]
        return await asyncio.to_thread(
            scan, root, listing, instructions, project, commit, generated_at, previous
        )


async def previous_of(
    session: AsyncSession, store: ObjectStore, org_id: UUID, project_id: UUID, commit: str
) -> dict[str, Any] | None:
    """The knowledge base of the latest earlier version that has one (what changed is told
    against it); None for the first."""
    rows = await session.execute(
        text(
            "SELECT commit_sha FROM project_versions WHERE project_id = :p AND commit_sha <> :c "
            "ORDER BY version_no DESC LIMIT :n"
        ),
        {"p": project_id, "c": commit, "n": PREVIOUS_LOOKBACK},
    )
    for (sha,) in rows:
        found = await stored(store, org_id, project_id, str(sha).strip())
        if found is not None:
            return found
    return None


async def compute(
    workspace: WorkspaceService,
    store: ObjectStore,
    org_id: UUID,
    project_id: UUID,
    commit: str,
    project: str,
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The knowledge base of ``commit``: the stored one, else built now and stored."""
    existing = await stored(store, org_id, project_id, commit)
    if existing is not None:
        return existing
    knowledge = await build(workspace, org_id, project_id, commit, project, previous)
    body = json.dumps(knowledge, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) <= MAX_STORED_BYTES:
        with tempfile.TemporaryDirectory(prefix="aifp-knowledge-") as tmp:
            path = Path(tmp) / "knowledge.json"
            path.write_bytes(body)
            await store.put_file(
                key_for(org_id, project_id, commit), path, content_type="application/json"
            )
    else:  # never expected; the documents cap their lists
        log.warning("knowledge.too_large", project_id=str(project_id), bytes=len(body))
    # As one field: a summary key named "stack" collides with the log renderer's own.
    log.info(
        "knowledge.built", project_id=str(project_id), commit=commit, summary=knowledge["summary"]
    )
    return knowledge


def is_ours(source_refs: list[dict[str, Any]] | None) -> bool:
    """Whether a memory entry was written by the knowledge base."""
    return any(isinstance(r, dict) and r.get("type") == SOURCE for r in source_refs or [])


async def remember(
    session: AsyncSession, org_id: UUID, project_id: UUID, knowledge: dict[str, Any]
) -> list[str]:
    """Write the memory summaries where no other writer owns the memory (an entry not written
    by the knowledge base, the architect's summary say); returns the kinds written. The caller
    holds a tenant transaction."""
    written: list[str] = []
    for name, kind in MEMORY_KINDS.items():
        content = (knowledge.get("memory") or {}).get(name)
        if not content:
            continue
        current = await memory.current(session, project_id, kind)
        if current is not None and not is_ours(current.source_refs):
            continue
        await memory.put(
            session,
            organization_id=org_id,
            project_id=project_id,
            kind=kind,
            content=content,
            owner_role=OWNER,
            source_refs=[{"type": SOURCE, "commit": knowledge["commit"], "version": VERSION}],
        )
        written.append(name)
    return written


def files(knowledge: dict[str, Any]) -> dict[str, bytes]:
    """The documents as files of the ``.ai-factory/knowledge/`` projection."""
    docs: dict[str, str] = knowledge.get("documents") or {}
    out = {
        f"{DIRECTORY}/{name}": docs[name].encode("utf-8")
        for name in documents.NAMES
        if name in docs
    }
    index = [
        "# Knowledge base",
        "",
        f"Generated from commit `{str(knowledge.get('commit'))[:12]}`.",
        "",
    ]
    index += [f"- [{title}]({name})" for name, title in documents.DOCUMENTS if name in docs]
    out[f"{DIRECTORY}/README.md"] = ("\n".join(index) + "\n").encode("utf-8")
    return out


async def project_name(session: AsyncSession, project_id: UUID) -> str:
    name = await session.scalar(text("SELECT name FROM projects WHERE id = :p"), {"p": project_id})
    return str(name or "Application")


async def knowledge_build(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = f"{KNOWLEDGE_JOB} jobs are organization-scoped"
        raise PermanentJobError(msg)
    workspace: WorkspaceService = ctx.services["workspace"]
    store: ObjectStore = ctx.services["object_store"]
    org = job.organization_id
    project_id = UUID(str(job.payload["project_id"]))
    commit = str(job.payload["commit"])
    async with ctx.app_sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        name = await project_name(session, project_id)
        previous = (
            None
            if await stored(store, org, project_id, commit)
            else await previous_of(session, store, org, project_id, commit)
        )
    try:
        knowledge = await compute(workspace, store, org, project_id, commit, name, previous)
    except WorkspaceError as exc:
        msg = f"the commit could not be read: {exc}"
        raise PermanentJobError(msg) from exc
    async with ctx.app_sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
        # Only for the project's current version: an older commit's summary is not the code's.
        current = await session.scalar(
            text(
                "SELECT v.commit_sha FROM projects p JOIN project_versions v "
                "ON v.id = p.current_version_id WHERE p.id = :p"
            ),
            {"p": project_id},
        )
        if current is not None and str(current).strip() == commit:
            await remember(session, org, project_id, knowledge)


HANDLERS: dict[str, Handler] = {KNOWLEDGE_JOB: knowledge_build}
