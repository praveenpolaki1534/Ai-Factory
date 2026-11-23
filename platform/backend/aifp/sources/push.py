"""Pushing an extend project's delivered feature back to its source repository (17 §5.4, E4).

- :func:`request_push` (the api): a person allowed to approve deployments asks to push a
  completed feature run's result to a **new branch** of the Git repository the application was
  imported from, with a token that can write to it. The token is sealed for the worker into the
  job (09 SC-31, as for the import), never stored elsewhere; the run's ``summary.push`` says
  ``queued``.
- :func:`source_push` (the worker): the change since the import (the platform's baseline commit
  to the run's final checkpoint, ``.ai-factory/`` left out unless asked) becomes a binary patch.
  In a one-off import sandbox (:data:`aifp.sources.git.PUSH_SCRIPT`) the upstream commit the
  import came from is fetched, the patch applied on the new branch, committed and pushed: never an
  existing branch, never a force push. The token is deleted from the job once used.
  ``summary.push`` becomes ``pushed`` (with the commit and the provider's pull-request link) or
  ``failed`` (with why), and ``project.source_pushed`` is emitted.

The branch carries every change since the import, based on the imported upstream commit, so it
merges into the repository like any contributor's branch.
"""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core import sealing
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, field_error, not_found, problem
from aifp.events.service import emit
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import ProjectPermission
from aifp.jobs.queue import Job, enqueue
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.projects.service import ProjectAccess, require
from aifp.sandbox.client import SandboxUnavailableError
from aifp.sources import git
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = structlog.get_logger(__name__)

PUSH_JOB = "source_push"
# aifp.integrations.service.STATUS_JOB, by name: the run's items in the project's tool hear about
# the pull request (E10). The sources layer cannot import the integrations layer beside it; a
# unit test keeps the two names equal.
INTEGRATION_STATUS_JOB = "integration_status"
ONTO = ("imported", "latest")
TOKEN_PURPOSE = "git_push_token"  # noqa: S105 - an AAD label, not a secret
CONTEXT_DIR = ".ai-factory"
PUSH_TIMEOUT_S = 600
ACTIVE = frozenset({"queued", "pushing"})


def default_branch(run_no: int) -> str:
    return f"ai-factory/feature-{run_no}"


def _token_aad(org: UUID, run_id: UUID) -> bytes:
    return sealing.aad(
        organization_id=org, table="execution_runs", record_id=run_id, purpose=TOKEN_PURPOSE
    )


async def _source(session: AsyncSession, project_id: UUID) -> Any:
    return (
        await session.execute(
            text(
                "SELECT s.kind, s.repo_url, s.requested_ref, s.resolved_commit_sha, "
                "v.commit_sha AS baseline_commit FROM project_sources s LEFT JOIN "
                "project_versions v ON v.id = s.baseline_version_id WHERE s.project_id = :p "
                "AND s.status = 'imported' ORDER BY s.created_at DESC LIMIT 1"
            ),
            {"p": project_id},
        )
    ).one_or_none()


async def _set_push(session: AsyncSession, run_id: UUID, push: dict[str, Any]) -> None:
    await session.execute(
        text(
            "UPDATE execution_runs SET summary = COALESCE(summary, '{}'::jsonb) || "
            "jsonb_build_object('push', CAST(:p AS jsonb)) WHERE id = :r"
        ),
        {"r": run_id, "p": json.dumps(push)},
    )


async def request_push(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    run_id: UUID,
    branch: str | None,
    username: str | None,
    token: str | None,
    include_context: bool,
    sealer: sealing.Sealer | None,
    onto: str = "imported",
    allowed_hosts: list[str],
    user_id: UUID,
    meta: RequestMeta,
) -> dict[str, Any]:
    """Queue the push of a completed feature run; returns the run's ``summary.push``."""
    require(access, ProjectPermission.APPROVE_DEPLOYMENT)
    project = access.project
    source = await _source(session, project.id)
    if source is None or source.kind != "git" or not source.resolved_commit_sha:
        raise conflict(
            "Only an application imported from a Git repository can be pushed back to it",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    run = (
        await session.execute(
            text(
                "SELECT run_no, kind, status, checkpoint_end_id, summary FROM execution_runs "
                "WHERE id = :r AND project_id = :p FOR UPDATE"
            ),
            {"r": run_id, "p": project.id},
        )
    ).one_or_none()
    if run is None:
        raise not_found()
    if run.kind != "feature" or run.status != "completed" or run.checkpoint_end_id is None:
        raise conflict(
            "Only a completed feature run's result can be pushed",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    current = (run.summary or {}).get("push") or {}
    if current.get("status") in ACTIVE:
        raise conflict("A push of this run is already under way")
    try:
        repo = git.validate_url(source.repo_url or "", allowed_hosts)
        chosen = git.validate_ref(branch or default_branch(run.run_no)) or ""
    except git.GitUrlRejectedError as exc:
        raise field_error("branch", str(exc), "invalid_value") from exc
    if chosen.endswith((".lock", "/")) or "//" in chosen or chosen.startswith("-"):
        raise field_error("branch", "The branch name is not valid", "invalid_value")
    if not token:
        raise field_error("token", "A token that can write to the repository is needed", "missing")
    if onto not in ONTO:
        raise field_error(
            "onto", "Push onto the imported commit or the latest one", "invalid_value"
        )
    if sealer is None:
        raise problem(
            ProblemCode.GIT_URL_REJECTED,
            422,
            "Pushing needs credential sealing, which this platform has not configured "
            "(AIFP_MASTER_PUBLIC_KEY)",
        )
    secret = json.dumps({"user": (username or "x-access-token").strip(), "token": token})
    sealed = sealer.seal(secret, _token_aad(project.organization_id, run_id))
    del secret
    push = {
        "status": "queued",
        "branch": chosen,
        "repository": repo.url,
        "include_context": include_context,
        "onto": onto,
        "requested_by": str(user_id),
        "requested_at": datetime.now(UTC).isoformat(),
    }
    await _set_push(session, run_id, push)
    await enqueue(
        session,
        job_type=PUSH_JOB,
        payload={
            "project_id": str(project.id),
            "run_id": str(run_id),
            "branch": chosen,
            "include_context": include_context,
            "onto": onto,
            "token": {
                "ciphertext": base64.b64encode(sealed.ciphertext).decode(),
                "nonce": base64.b64encode(sealed.nonce).decode(),
                "wrapped_dek": base64.b64encode(sealed.wrapped_dek).decode(),
                "kek_id": sealed.kek_id,
            },
        },
        organization_id=project.organization_id,
        queue="ingestion",
        dedupe_key=f"push:{run_id}:{chosen}",
        max_attempts=3,
    )
    await audit.record(
        session,
        action="source.push",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="execution_run",
        target_id=run_id,
        # The repository and branch only, never the token.
        details={
            "repo_url": repo.url,
            "branch": chosen,
            "include_context": include_context,
            "onto": onto,
        },
    )
    return push


async def _forget_token(ctx: JobContext, job: Job) -> None:
    """Delete the sealed token from the job once it is no longer needed (SC-31)."""
    if "token" not in job.payload or ctx.system_sessions is None:
        return
    async with ctx.system_sessions() as s, s.begin():
        await s.execute(
            text(
                "UPDATE jobs SET payload = payload - 'token' WHERE id = :id "
                "AND organization_id = :org"
            ),
            {"id": job.id, "org": job.organization_id},
        )


def message(request: str, run_no: int) -> str:
    """The pushed commit's message: the request's first line, then where it came from."""
    first = (request.strip().splitlines() or ["A feature"])[0][:72]
    return f"{first}\n\nBuilt by AI Factory, run #{run_no}.\n"


async def source_push(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = f"{PUSH_JOB} jobs are organization-scoped"
        raise PermanentJobError(msg)
    org = job.organization_id
    project_id = UUID(str(job.payload["project_id"]))
    run_id = UUID(str(job.payload["run_id"]))
    branch = str(job.payload["branch"])
    include_context = bool(job.payload.get("include_context"))
    onto = str(job.payload.get("onto") or "imported")
    workspace: WorkspaceService = ctx.services["workspace"]
    settings = ctx.services.get("settings")
    last_attempt = job.attempts + 1 >= job.max_attempts

    async def finish(push: dict[str, Any]) -> None:
        await _forget_token(ctx, job)
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            row = await s.scalar(
                text("SELECT summary->'push' FROM execution_runs WHERE id = :r"), {"r": run_id}
            )
            merged = {**(row or {}), **push, "finished_at": datetime.now(UTC).isoformat()}
            await _set_push(s, run_id, merged)
            await emit(
                s,
                organization_id=org,
                project_id=project_id,
                run_id=run_id,
                type="project.source_pushed",
                data={k: merged.get(k) for k in ("status", "branch", "commit", "error")}
                | {"run_id": str(run_id)},
            )
        log.info("source_push.done", run_id=str(run_id), status=push.get("status"))

    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        source = await _source(s, project_id)
        run = (
            await s.execute(
                text(
                    "SELECT r.run_no, r.params, v.commit_sha AS head FROM execution_runs r "
                    "LEFT JOIN project_versions v ON v.id = r.checkpoint_end_id WHERE r.id = :r"
                ),
                {"r": run_id},
            )
        ).one_or_none()
        if run is not None:
            row = await s.scalar(
                text("SELECT summary->'push' FROM execution_runs WHERE id = :r"), {"r": run_id}
            )
            await _set_push(s, run_id, {**(row or {}), "status": "pushing"})
    if source is None or run is None or not run.head or not source.baseline_commit:
        await finish({"status": "failed", "error": "The run or its imported source is gone"})
        return

    client = getattr(ctx.services.get("sandboxes"), "client", None)
    if client is None or not hasattr(client, "import_exec") or not getattr(client, "egress", False):
        await finish({"status": "failed", "error": "Pushing needs the sandbox-runner with egress"})
        return
    allowed = list(getattr(settings, "git_allowed_hosts", git.DEFAULT_HOSTS))
    try:
        repo = git.validate_url(source.repo_url or "", allowed)
        await git.check_resolution(repo.host)
    except git.GitUrlRejectedError as exc:
        await finish({"status": "failed", "error": str(exc)})
        return

    sealed = job.payload.get("token")
    keyring: sealing.KeyRing | None = ctx.services.get("keyring")
    if not sealed or keyring is None:
        await finish(
            {"status": "failed", "error": "The token is gone or cannot be read; push again"}
        )
        return
    try:
        secret = json.loads(
            keyring.unseal(
                ciphertext=base64.b64decode(sealed["ciphertext"]),
                nonce=base64.b64decode(sealed["nonce"]),
                wrapped_dek=base64.b64decode(sealed["wrapped_dek"]),
                kek_id=int(sealed["kek_id"]),
                associated_data=_token_aad(org, run_id),
            )
        )
    except (sealing.UnsealError, ValueError, KeyError):
        await finish({"status": "failed", "error": "The token could not be read"})
        return
    stdin: str | None = f"{secret['user']}\n{secret['token']}\n"
    del secret

    repo_dir = workspace.repo_dir(org, project_id)
    pathspec = ["--", "."] + ([] if include_context else [f":(exclude){CONTEXT_DIR}"])
    try:
        patch = await workspace.git_bytes(
            repo_dir, "diff", "--binary", "--full-index", "--no-color",
            str(source.baseline_commit), str(run.head), *pathspec,
        )  # fmt: skip
    except WorkspaceError as exc:
        await finish({"status": "failed", "error": f"The change could not be read: {exc}"})
        return
    if not patch.strip():
        await finish({"status": "failed", "error": "There is no change to push"})
        return
    work = workspace.project_dir(org, project_id) / "pushes" / str(run_id)
    await asyncio.to_thread(shutil.rmtree, work, True)
    await asyncio.to_thread(work.mkdir, 0o755, True, True)
    await asyncio.to_thread((work / "change.patch").write_bytes, patch)
    request = str((run.params or {}).get("prompt") or "")
    await asyncio.to_thread(
        (work / "message.txt").write_text, message(request, int(run.run_no)), "utf-8"
    )
    argv = ["sh", "-c", git.PUSH_SCRIPT, "aifp-push", "token", repo.url,
            str(source.resolved_commit_sha), branch, source.requested_ref or "",
            onto if onto in ONTO else "imported"]  # fmt: skip
    try:
        result = await client.import_exec(work, argv, stdin=stdin, timeout_s=PUSH_TIMEOUT_S)
    except SandboxUnavailableError as exc:
        log.warning("source_push.sandbox", run_id=str(run_id), error=str(exc))
        if last_attempt:
            await finish(
                {"status": "failed", "error": "No sandbox was available; push again later"}
            )
            return
        raise  # retried with backoff; the token stays sealed in the job until then
    finally:
        stdin = None
        await asyncio.to_thread(shutil.rmtree, work, True)
    if result.status != "exited" or result.exit_code != 0:
        reason = git.PUSH_EXIT.get(int(result.exit_code or 0)) or (
            "the push timed out"
            if result.status == "timeout"
            else "the repository refused the push"
        )
        await finish({"status": "failed", "error": reason[:300]})
        return
    pushed = ((result.stdout or "").strip().splitlines() or [""])[-1].strip()
    compare = git.compare_url(repo, branch, source.requested_ref)
    await finish(
        {
            "status": "pushed",
            "commit": pushed if len(pushed) == 40 else None,
            "compare_url": compare,
            "error": None,
        }
    )
    if (run.params or {}).get("external_items"):
        # E10: the items the run built, in the project's tool, get the pull request's link.
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await enqueue(
                s,
                job_type=INTEGRATION_STATUS_JOB,
                payload={"run_id": str(run_id), "event": "pushed", "branch": branch,
                         "link": compare},
                organization_id=org,
                queue="ingestion",
                dedupe_key=f"integration-status:{run_id}:pushed:{branch}",
                max_attempts=5,
            )  # fmt: skip


HANDLERS: dict[str, Handler] = {PUSH_JOB: source_push}
