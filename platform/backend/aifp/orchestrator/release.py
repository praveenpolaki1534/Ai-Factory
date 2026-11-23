"""What a run's checkpoints write for the people who receive the build (G-17): the generated
documentation and the release report.

Two steps of a checkpoint's job (:func:`aifp.orchestrator.checkpoints.gate_run`), both best
effort: neither can fail or delay the checkpoint, and each says what it could not do.

**Before the gates**, with the ``.ai-factory/`` projection (:func:`write_documents`):
``docs/API.md``, ``docs/DATA_MODEL.md`` and ``docs/RELEASE_NOTES.md``
(:mod:`aifp.exports.appdocs`) are generated from the run branch's own files and from the run's
tasks, and committed. They are therefore part of the commit the gates validate and the version
tags, and cannot go stale: they are regenerated at every checkpoint, the final one included
(at every one, like the projection, so that checkpoints that come due together still validate
one head and reuse each other's results). A document that cannot be
produced for the project's stack is not written (no placeholder); the reason goes into the
release report. A file at one of those paths that the platform did not generate (it does not
start with :data:`aifp.exports.appdocs.MARKER`) is someone's own and is left as it is.

**After the final checkpoint's gates** (:func:`record`): the release report
(:mod:`aifp.exports.release_report`) is built from the gates' outcomes and the run's records,
and stored in the object store under the commit (:func:`key_for`), where the export's
``delivery/`` folder reads it (:func:`stored`) and writes it as ``delivery/RELEASE_REPORT.md``
with its JSON twin. It is not committed to the repository: its content is the validation of a
commit, so it cannot be in that commit, and a commit added afterwards would put ``main`` ahead
of the version the gates validated and the tag names (``main``, the final tag and the version
are one commit, and stay so). The checkpoint's state keeps the verdict
(``summary.checkpoints.final.release``).
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore, ObjectStoreError, project_key
from aifp.exports import appdocs, release_report
from aifp.orchestrator.models import ExecutionRun, ExecutionTask
from aifp.orchestrator.states import SATISFIED_TASK
from aifp.projects.models import Project
from aifp.scorecard import service as scorecards
from aifp.workspace.projection import DOCS_COMMIT_MESSAGE, GENERATED_PATHS
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = get_logger(__name__)

MAX_SOURCE_FILES = 4000
MAX_STORED_BYTES = 2 * 1024 * 1024
DEFAULT_TARGET = 8.5
# Roles whose completed tasks are not features of the product.
_SUPPORT_ROLES = frozenset(
    {"orchestrator", "code_review", "security", "testing", "debugging", "documentation", "devops"}
)
_FAILURES: tuple[type[Exception], ...] = (
    WorkspaceError,
    ObjectStoreError,
    LookupError,
    ValueError,
    OSError,
)


@dataclass(slots=True)
class Generated:
    """What :func:`write_documents` did: each document with whether it was written, from what,
    or why not; and the environment check of the same files, for the release report."""

    documents: list[dict[str, Any]] = field(default_factory=list)
    env_check: dict[str, Any] | None = None
    commit: str | None = None


def key_for(org_id: UUID, project_id: UUID, commit: str) -> str:
    return project_key(org_id, project_id, "release-reports", f"{commit}.json")


async def stored(
    store: ObjectStore, org_id: UUID, project_id: UUID, commit: str
) -> dict[str, Any] | None:
    """The release report recorded for ``commit``, or None when its final check never ran."""
    key = key_for(org_id, project_id, commit)
    try:
        if not await store.exists(key):
            return None
        data = json.loads(await store.read_head(key, MAX_STORED_BYTES))
    except (ValueError, ObjectStoreError):
        return None
    return data if isinstance(data, dict) else None


async def source_files(
    workspace: WorkspaceService, org_id: UUID, project_id: UUID, commit: str
) -> dict[str, bytes]:
    """The files of ``commit`` the generators read: the Python sources, ``.env.example`` files,
    a committed OpenAPI document, and the generated documents already there."""
    tree = await workspace.tree(org_id, project_id, commit)
    wanted = [
        f
        for f in tree
        if (f.path.endswith(".py") and f.size <= appdocs.MAX_SOURCE_BYTES)
        or PurePosixPath(f.path).name == appdocs.ENV_EXAMPLE
        or PurePosixPath(f.path).name.startswith("openapi.")
        or f.path in GENERATED_PATHS
    ][:MAX_SOURCE_FILES]
    blobs = await workspace.read_blobs(org_id, project_id, [f.blob for f in wanted])
    return {f.path: blobs[f.blob] for f in wanted if f.blob in blobs}


def notes_from(
    tasks: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Mapping[str, Any]],
    checkpoints: Mapping[str, Any],
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """``(features, fixes, open items)`` of a run for its release notes.

    ``tasks``: ``{key, title, role, status, cause, requirement_keys, summary, mandatory}``;
    ``requirements``: the live requirements the tasks name, by key (``{title, description,
    parent}``; an acceptance criterion stands for its parent); ``checkpoints``: the run's
    checkpoint states.

    A feature is listed when every task that names it is done. A run whose tasks name no
    requirement lists its completed building tasks instead. Fixes are the completed debugging
    tasks' own summaries. Open items: tasks that did not complete, checkpoints that failed and
    stories the browser check of the last passed checkpoint did not verify (a checkpoint that
    passed with its story failures listed for review)."""
    by_feature: dict[str, list[bool]] = {}
    for task in tasks:
        for key in task.get("requirement_keys") or []:
            record = requirements.get(str(key))
            if record is None:
                continue
            feature = str(record.get("parent") or key)
            by_feature.setdefault(feature, []).append(str(task.get("status")) in SATISFIED_TASK)
    features: list[tuple[str, str]] = []
    for key in sorted(by_feature):
        record = requirements.get(key)
        if record is not None and all(by_feature[key]):
            title = f"{key} {record.get('title') or ''}".strip()
            features.append((title, str(record.get("description") or "")))
    if not by_feature:
        features = [
            (str(t.get("title") or t.get("key")), str(t.get("summary") or ""))
            for t in tasks
            if str(t.get("status")) == "completed"
            and t.get("cause") == "plan"
            and t.get("role") not in _SUPPORT_ROLES
        ]
    fixes = [
        str(t.get("summary") or t.get("title") or t.get("key"))
        for t in tasks
        if str(t.get("status")) == "completed"
        and (t.get("cause") == "debug" or t.get("role") == "debugging")
    ]
    open_items = [
        f"Task not completed ({t.get('status')}): {t.get('title') or t.get('key')}"
        for t in tasks
        if str(t.get("status")) in {"failed", "blocked", "cancelled"} and t.get("mandatory", True)
    ]
    proof: Mapping[str, Any] | None = None
    for name in sorted(checkpoints):
        state = checkpoints[name]
        if not isinstance(state, Mapping):
            continue
        if state.get("status") == "failed" and name != "final":
            reason = str(state.get("reason") or "its gates failed")
            open_items.append(f"Checkpoint {name} failed: {reason}")
        # Only a checkpoint that passed: the notes are written before a checkpoint's gates run,
        # so the stories of one that is being fixed are what its last failed check saw, and the
        # check about to run decides them (a real build's notes said "not verified" of a story
        # its final check then verified).
        if isinstance(state.get("stories"), Mapping) and state.get("status") == "passed":
            proof = state["stories"] if proof is None or name == "final" else proof
    open_items += [
        f"Story {story} is not verified: its browser test did not pass at the last check"
        for story in sorted({str(s) for s in (proof or {}).get("failing") or []})
    ]
    return features, fixes, open_items


def _task_view(task: ExecutionTask) -> dict[str, Any]:
    result = task.result if isinstance(task.result, dict) else {}
    return {
        "key": task.task_key,
        "title": task.title,
        "role": task.role,
        "status": task.status,
        "cause": task.inserted_cause,
        "requirement_keys": list(task.requirement_keys or []),
        "summary": result.get("summary") or "",
        "mandatory": task.is_mandatory,
        "test_integrity": result.get("test_integrity") or [],
    }


async def _requirements(
    session: AsyncSession, project_id: UUID, keys: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """The live requirements with these keys and the parents of the criteria among them."""
    if not keys:
        return {}
    rows = await session.execute(
        text(
            "SELECT r.req_key, r.kind, r.title, r.description, p.req_key AS parent, "
            "p.title AS parent_title, p.description AS parent_description, p.kind AS parent_kind "
            "FROM project_requirements r LEFT JOIN project_requirements p ON p.id = r.parent_id "
            "WHERE r.project_id = :p AND r.req_key = ANY(:keys) "
            "AND r.req_status NOT IN ('rejected', 'superseded', 'duplicate', 'conflicting')"
        ),
        {"p": project_id, "keys": sorted(set(keys))},
    )
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        criterion = row.kind == "acceptance_criterion" and row.parent is not None
        found[row.req_key] = {
            "title": row.title,
            "description": row.description,
            "kind": row.kind,
            "parent": row.parent if criterion else None,
        }
        if criterion:
            found.setdefault(
                row.parent,
                {
                    "title": row.parent_title,
                    "description": row.parent_description,
                    "kind": row.parent_kind,
                    "parent": None,
                },
            )
    return found


async def _lock_merges(session: AsyncSession, project_id: UUID) -> None:
    # The project's merge lock (08 §A15.2 step 6): no task merge interleaves with the commit.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"merge:{project_id}"},
    )


def plan_documents(
    files: Mapping[str, bytes], notes_section: tuple[int, str] | None
) -> tuple[dict[str, bytes], list[str], Generated]:
    """What to write and remove for the files of the run branch: ``(to write, to remove, what
    was done)``. Pure, so the rules are testable: a generated document replaces the platform's
    own earlier one or fills an empty place; someone else's file at that path is left alone; a
    document that can no longer be produced is removed when it was the platform's."""
    write: dict[str, bytes] = {}
    remove: list[str] = []
    done = Generated(env_check=appdocs.env_check(files))

    def own(path: str) -> bool:
        return files[path].decode("utf-8", "replace").startswith(appdocs.MARKER)

    for doc in (appdocs.api_reference(files), appdocs.data_model(files)):
        entry: dict[str, Any] = {"path": doc.path, "written": False, "source": doc.source}
        if doc.path in files and not own(doc.path):
            entry["reason"] = "a file the platform did not generate is at that path; it was kept"
        elif doc.text is None:
            entry["reason"] = doc.reason
            if doc.path in files:
                remove.append(doc.path)
        else:
            write[doc.path] = doc.text.encode("utf-8")
            entry.update(written=True, count=doc.count)
        done.documents.append(entry)
    notes: dict[str, Any] = {
        "path": appdocs.RELEASE_NOTES_PATH,
        "written": False,
        "source": "the run's completed tasks and requirements",
    }
    if notes_section is None:
        notes["reason"] = "the run's tasks could not be read"
    elif appdocs.RELEASE_NOTES_PATH in files and not own(appdocs.RELEASE_NOTES_PATH):
        notes["reason"] = "a file the platform did not generate is at that path; it was kept"
    else:
        existing = files.get(appdocs.RELEASE_NOTES_PATH)
        text_ = appdocs.release_notes(
            existing.decode("utf-8", "replace") if existing is not None else None, *notes_section
        )
        write[appdocs.RELEASE_NOTES_PATH] = text_.encode("utf-8")
        notes["written"] = True
    done.documents.append(notes)
    return write, remove, done


async def write_documents(
    sessions: async_sessionmaker[AsyncSession],
    workspace: WorkspaceService,
    org: UUID,
    run_id: UUID,
) -> Generated:
    """Generate and commit the documents on the run branch before the final gates (see the
    module). Never raises: what could not be done is in the result's reasons."""
    try:
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
            if run is None:
                return Generated()
            project_id, run_no = run.project_id, run.run_no
            tasks = [
                _task_view(t)
                for t in await session.scalars(
                    select(ExecutionTask)
                    .where(ExecutionTask.run_id == run_id)
                    .order_by(ExecutionTask.created_at, ExecutionTask.task_key)
                )
            ]
            keys = [k for t in tasks for k in t["requirement_keys"]]
            requirements = await _requirements(session, project_id, keys)
            checkpoints = dict((run.summary or {}).get("checkpoints") or {})
            day = run.created_at.date().isoformat()
        features, fixes, open_items = notes_from(tasks, requirements, checkpoints)
        section = appdocs.release_section(
            run_no, day, features=features, fixes=fixes, open_items=open_items
        )
        head = await workspace.ensure_run_branch(org, project_id, run_no)
        files = await source_files(workspace, org, project_id, head)
        write, remove, done = plan_documents(files, (run_no, section))
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            await _lock_merges(session, project_id)
            done.commit = await workspace.commit_generated(
                org, project_id, run_no, write, remove=remove, message=DOCS_COMMIT_MESSAGE
            )
        return done
    except _FAILURES as exc:
        log.warning("release.documents_not_written", run_id=str(run_id), error=str(exc)[:300])
        reason = f"the documents could not be generated: {type(exc).__name__}"
        return Generated(
            documents=[
                {"path": path, "written": False, "reason": reason, "source": None}
                for path in (appdocs.API_PATH, appdocs.DATA_MODEL_PATH, appdocs.RELEASE_NOTES_PATH)
            ]
        )


def outcome_view(outcome: Any) -> dict[str, Any]:
    """A gate outcome as the report reads it."""
    return {
        "gate_type": outcome.gate_type,
        "status": outcome.status,
        "reason": outcome.reason,
        "blockers": list(outcome.blockers or []),
        "metrics": dict(outcome.metrics or {}),
    }


def review_findings(rows: Sequence[Any]) -> list[dict[str, Any]]:
    """The open findings of the run's reviews, from each review task's latest ``code_review``
    result as the executor stored it (:mod:`aifp.gates.review`): its blockers (blocking while
    the review still fails; listed for the owners once it was turned into a warning) and the
    non-blocking warnings and errors it kept in its metrics."""
    found: list[dict[str, Any]] = []
    for row in rows:
        result = row.result if isinstance(row.result, dict) else {}
        found_metrics = result.get("metrics")
        metrics = found_metrics if isinstance(found_metrics, dict) else {}
        for item in result.get("blockers") or []:
            if isinstance(item, dict):
                found.append({**item, "blocking": row.status == "fail", "task": row.task_key})
        for item in metrics.get("non_blocking") or []:
            if isinstance(item, dict) and item.get("severity") in {"error", "warning"}:
                found.append({**item, "blocking": False, "task": row.task_key})
    return found


def story_facts(
    final_proof: Mapping[str, Any] | None,
    checkpoints: Mapping[str, Any],
    order: Sequence[str],
) -> tuple[Mapping[str, Any] | None, str | None]:
    """The story proof the report cites and the checkpoint it is from: the final check's own
    when it ran the stories, else the latest earlier checkpoint's (a fix run's final check does
    not walk the stories again)."""
    if final_proof is not None:
        return final_proof, "final"
    for name in reversed([n for n in order if n != "final"]):
        state = checkpoints.get(name)
        if isinstance(state, Mapping) and isinstance(state.get("stories"), Mapping):
            return state["stories"], name
    return None, None


async def record(
    sessions: async_sessionmaker[AsyncSession],
    workspace: WorkspaceService,
    store: ObjectStore | None,
    org: UUID,
    run_id: UUID,
    *,
    head: str,
    outcomes: Sequence[Any],
    passed: bool,
    story_proof: Mapping[str, Any] | None,
    generated: Generated | None,
) -> dict[str, Any] | None:
    """Build the release report of the final check on ``head`` and store it under the commit.
    Returns the report, or None when it could not be built. Never raises."""
    try:
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org):
            run = await session.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
            if run is None:
                return None
            project = await session.scalar(select(Project).where(Project.id == run.project_id))
            tasks = [
                _task_view(t)
                for t in await session.scalars(
                    select(ExecutionTask)
                    .where(ExecutionTask.run_id == run_id)
                    .order_by(ExecutionTask.task_key)
                )
            ]
            reviews = (
                await session.execute(
                    text(
                        "SELECT DISTINCT ON (g.task_id) g.status, g.result, t.task_key "
                        "FROM quality_gate_results g JOIN execution_tasks t ON t.id = g.task_id "
                        "WHERE g.project_id = :p AND g.run_id = :r AND g.gate_type = "
                        "'code_review' AND g.scope = 'task' "
                        "ORDER BY g.task_id, g.created_at DESC, g.id DESC"
                    ),
                    {"p": run.project_id, "r": run_id},
                )
            ).all()
            migrated = (
                await session.execute(
                    text(
                        "SELECT status, result ->> 'reason' AS reason, scope, commit_sha "
                        "FROM quality_gate_results WHERE run_id = :r AND gate_type = "
                        "'db_migration' ORDER BY created_at DESC, id DESC LIMIT 1"
                    ),
                    {"r": run_id},
                )
            ).first()
            keys = [k for t in tasks for k in t["requirement_keys"]]
            requirements = await _requirements(session, run.project_id, keys)
            checkpoints = dict((run.summary or {}).get("checkpoints") or {})
            order = [str(c.get("name")) for c in (run.plan or {}).get("checkpoints", [])]
            settings = dict(project.settings or {}) if project is not None else {}
            project_id, run_no = run.project_id, run.run_no
            name = project.name if project is not None else ""
        raw = (settings.get("readiness") or {}).get("target")
        target = (
            float(raw)
            if isinstance(raw, int | float) and not isinstance(raw, bool) and 0 < raw <= 10
            else DEFAULT_TARGET
        )
        card: dict[str, Any] | None = None
        if store is not None:
            try:
                card = await scorecards.compute(workspace, store, org, project_id, head)
            except _FAILURES as exc:
                log.warning("release.scorecard_unavailable", run_id=str(run_id), error=str(exc))
        views = [outcome_view(o) for o in outcomes]
        final_migration = next((v for v in views if v["gate_type"] == "db_migration"), None)
        if final_migration is not None:
            migration: dict[str, Any] | None = {
                "status": final_migration["status"],
                "reason": final_migration["reason"],
                "source": "the final checkpoint",
            }
        elif migrated is not None:
            migration = {
                "status": migrated.status,
                "reason": migrated.reason,
                "source": f"a {migrated.scope} gate of this run at commit "
                f"{str(migrated.commit_sha).strip()[:12]}",
            }
        else:
            migration = None
        proof, proof_checkpoint = story_facts(story_proof, checkpoints, order)
        stories = sorted(
            key for key, record_ in requirements.items() if record_.get("kind") == "user_story"
        )
        report = release_report.build(
            {
                "project": name,
                "run_no": run_no,
                "commit": head,
                "date": datetime.now(UTC).isoformat(timespec="seconds"),
                "checkpoint_passed": passed,
                "gates": views,
                "story_proof": proof,
                "story_proof_checkpoint": proof_checkpoint,
                "stories_in_scope": stories,
                "review_findings": review_findings(reviews),
                "test_integrity": [
                    {"task": t["key"], "findings": _integrity_lines(t["test_integrity"])}
                    for t in tasks
                    if t["test_integrity"]
                ],
                "scorecard": card,
                "target": target,
                "env_check": generated.env_check if generated is not None else None,
                "migration": migration,
                "dependencies_added": None,  # not recorded by the platform
                "documents": generated.documents if generated is not None else [],
            }
        )
        if store is not None:
            with tempfile.TemporaryDirectory(prefix="aifp-release-") as tmp:
                path = Path(tmp) / "report.json"
                path.write_text(json.dumps(report, sort_keys=True), encoding="utf-8")
                await store.put_file(
                    key_for(org, project_id, head), path, content_type="application/json"
                )
        log.info(
            "release.report_recorded",
            run_id=str(run_id),
            commit=head,
            verdict=report["verdict"]["status"],
        )
        return report
    except _FAILURES as exc:
        log.warning("release.report_not_recorded", run_id=str(run_id), error=str(exc)[:300])
        return None


def _integrity_lines(items: Any) -> list[str]:
    """The weakened-test scan's findings of a task (:mod:`aifp.gates.tamper`) as lines."""
    lines: list[str] = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, Mapping):  # {rule, file, line, detail}
            where = str(item.get("file") or "")
            if where and item.get("line"):
                where += f":{item['line']}"
            what = str(item.get("detail") or item.get("rule") or "")
            rule = f" ({item['rule']})" if item.get("rule") and item.get("detail") else ""
            lines.append(f"{where}: {what}{rule}".strip(": "))
        elif item:
            lines.append(str(item))
    return lines
