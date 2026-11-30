"""Worker entrypoint (03 §5, 12 §5.1).

    python -m aifp.main_worker              # run the claim loop until SIGTERM/SIGINT/SIGBREAK
    python -m aifp.main_worker healthcheck  # exit 0 if the loop heartbeat is fresh (< 30 s)

Registered handlers (05 §4.9): ``run_orchestrate`` (P3, one per active run), ``gate_run``,
``index_codebase`` (P3, the code index after merges, 14 §7), and, only when
``AIFP_MASTER_KEY`` is set (they unseal provider keys):
``credential_test`` (P1 E1.7) and ``classify_document`` (P2, through the LLM gateway).
``ingest_document`` (P4) extracts text documents into chunks. The worker also runs
platform maintenance: reaping expired job leases, keeping ``run_events`` partitions two months
ahead (05 §6), releasing budget reservations left by crashed model calls (07 §7.4), rolling
``model_usage`` up into ``token_usage`` (07 §11.1), expiring approvals nobody decided
(08 §A9; a suspended run has no orchestrator to do it), closing the sandboxes a stopped
worker left open (on start, every minute and on the way out), and, when enabled, the nightly
golden build (``golden_build``, :mod:`aifp.orchestrator.golden`).

A signal stops it gracefully (:mod:`aifp.jobs.worker`): nothing new is claimed, running jobs get
``AIFP_WORKER_DRAIN_TIMEOUT_S`` to finish, the rest go back to the queue at once with their
sandboxes closed. A second signal skips the wait. On Windows, Ctrl+C (SIGINT) and Ctrl+Break
(SIGBREAK) are caught; a process ended with TerminateProcess (``taskkill /F``) cannot be, and the
next worker's orphan cleanup and the lease reaper recover its jobs and sandboxes instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import os
import signal
import sys
import tempfile
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from aifp.agents import analysis as agent_analysis
from aifp.agents import analyst as agent_analyst
from aifp.agents import contradictions as agent_contradictions
from aifp.agents import executor as agent_executor
from aifp.agents import migration as agent_migration
from aifp.agents import modernize as agent_modernize
from aifp.agents import planner as agent_planner
from aifp.agents import plugin_sign_in, scope_requests
from aifp.agents import scope as agent_scope
from aifp.agents import specscore as agent_specscore
from aifp.agents import triage as agent_triage
from aifp.agents.playbooks import PlaybookLoader
from aifp.agents.plugin_calls import HttpPluginCaller
from aifp.agents.session import ClaudeCodeBackend
from aifp.agents.session_gateway import SessionGateway
from aifp.agents.session_status import check as session_account_check
from aifp.analytics.rollup import rollup_token_usage
from aifp.brand import designer as brand_designer
from aifp.context import classify
from aifp.context import ingest as document_ingest
from aifp.core.db import create_engine, create_sessionmaker
from aifp.core.logging import configure_logging, get_logger
from aifp.core.objectstore import ObjectStore, create_object_store
from aifp.core.sealing import (
    KeyRing,
    SealingError,
    keyring_from_settings,
    load_public_key,
)
from aifp.core.settings import Settings, get_settings, unknown_env_keys
from aifp.events.broker import EventBroker, asyncpg_dsn
from aifp.exports import service as export_service
from aifp.gates import webaudit
from aifp.gates.runner import GateRunner
from aifp.iam import audit_retention, idempotency
from aifp.indexing import jobs as indexing_jobs
from aifp.integrations import jobs as integration_jobs
from aifp.integrations import service as integration_service
from aifp.jobs.queue import JOB_WAKEUP_CHANNEL, JOB_WAKEUP_KEY
from aifp.jobs.worker import (
    Handler,
    JobContext,
    Lane,
    MaintenanceTask,
    Worker,
    WorkerConfig,
    heartbeat_age_s,
)
from aifp.knowledge import checks as knowledge_checks
from aifp.knowledge import service as knowledge_service
from aifp.llm import budget
from aifp.llm import tasks as llm_tasks
from aifp.llm.gateway import LLMGateway
from aifp.llm.health import CircuitBreaker
from aifp.llm.providers import CredentialProviders
from aifp.orchestrator import approvals as orchestrator_approvals
from aifp.orchestrator import checkpoints as orchestrator_checkpoints
from aifp.orchestrator import delivery as orchestrator_delivery
from aifp.orchestrator import golden as orchestrator_golden
from aifp.orchestrator import guards as orchestrator_guards
from aifp.orchestrator import integrity, quota_resume
from aifp.orchestrator import jobs as orchestrator_jobs
from aifp.orchestrator import lifecycle as project_lifecycle
from aifp.orchestrator import readiness as orchestrator_readiness
from aifp.orchestrator import rebuild as export_rebuild
from aifp.orchestrator import remember as orchestrator_remember
from aifp.orchestrator import versions as project_versions
from aifp.orchestrator.service import WAKEUP_CHANNEL
from aifp.preview import service as preview_service
from aifp.requirements import structured as structured_requirements
from aifp.requirements import unify as unify_requirements
from aifp.sandbox.client import SandboxClient, create_sandbox_client
from aifp.sandbox.health import SandboxHealth
from aifp.sandbox.parser import SandboxedParser
from aifp.sandbox.service import SandboxService, close_orphans
from aifp.scorecard import service as scorecard_service
from aifp.sources import push as source_push
from aifp.sources import service as source_service
from aifp.tools import design_map
from aifp.transform import delivery as transformation_delivery
from aifp.workspace import remote as workspace_remote
from aifp.workspace.service import WorkspaceService

log = get_logger(__name__)

HEARTBEAT_FILE = Path(tempfile.gettempdir()) / "aifp-worker.heartbeat"
HEALTHY_HEARTBEAT_AGE_S = 30.0
SYSTEM_POOL_SIZE = 2
_PR_SET_DUMPABLE = 4

# job_type -> handler that needs no secret material. Each phase adds its handlers (05 §4.9).
HANDLERS: dict[str, Handler] = {
    **orchestrator_jobs.HANDLERS,
    **orchestrator_checkpoints.HANDLERS,
    **indexing_jobs.HANDLERS,  # index_codebase (14 §7)
    **orchestrator_remember.HANDLERS,  # the same job, then main's summary and conventions
    **document_ingest.HANDLERS,  # ingest_document (03 §8.1)
    **structured_requirements.HANDLERS,  # extract_structured_requirements (14 §6.1)
    **unify_requirements.HANDLERS,  # unify_requirements (14 §6.1 steps 5, 7, 8)
    **export_service.HANDLERS,  # export_build (13 §2.23, 09 SC-44)
    **preview_service.HANDLERS,  # preview_start, preview_restart, preview_stop (08 Part D)
    **source_service.HANDLERS,  # source_import (13 §2.8: an uploaded ZIP becomes the baseline)
    **source_push.HANDLERS,  # source_push: a delivered feature to a branch of its repository
    **integration_jobs.HANDLERS,  # integration_check, _pull, _status (17 §6)
    **design_map.HANDLERS,  # design_map: a public Figma prototype's screens
    **workspace_remote.HANDLERS,  # workspace_read (13 §2.15: the api's file reads)
    **agent_migration.HANDLERS,  # migration_report: a completed migration's report (15 §12)
    **agent_modernize.HANDLERS,  # change_report: a modernize or feature run's (15 §20)
    **scorecard_service.HANDLERS,  # scorecard_assess: a checkpoint's production readiness
    **knowledge_service.HANDLERS,  # knowledge_build: an imported application's knowledge base
    **orchestrator_readiness.HANDLERS,  # readiness_review: score a delivery, fix up to the target
    **orchestrator_golden.HANDLERS,  # golden_build: the nightly golden build and its outcome
    **project_versions.HANDLERS,  # version_checkpoint, version_restore (13 §2.16)
    **project_lifecycle.HANDLERS,  # purge_project: a deleted project past its window (05 §11)
    **export_rebuild.HANDLERS,  # export_rebuild: does a source ZIP build and start on its own
}
# Handlers that unseal credentials: registered only when the worker holds a KEK private key, so
# a worker without one leaves those jobs queued for a worker that has it.
UNSEAL_HANDLERS: dict[str, Handler] = {
    **llm_tasks.HANDLERS,
    **classify.HANDLERS,
    **agent_executor.HANDLERS,
    **agent_planner.HANDLERS,
    **agent_triage.HANDLERS,
    **agent_analyst.HANDLERS,  # extract_requirements (14 §6.1 step 3)
    **agent_scope.HANDLERS,  # propose_scope: the whole product, proposed from the PRD
    **scope_requests.HANDLERS,  # scope_feature_request: a person's feature, checked and applied
    **agent_contradictions.HANDLERS,  # check_contradictions: pairs the lexical rule cannot decide
    **agent_specscore.HANDLERS,  # score_specification: an approved scope's quality, once
    **brand_designer.HANDLERS,  # brand_logo_ideas: four logos proposed for the application
    **agent_analysis.HANDLERS,  # run_analyze (13 §2.9)
    **plugin_sign_in.HANDLERS,  # plugin_oauth_exchange: a plugin MCP server's sign-in
}


# The run orchestrators: one long job per active run, mostly waiting for a wake-up.
ORCHESTRATOR_JOBS = frozenset(orchestrator_jobs.HANDLERS)
# Short jobs that unblock a run or a person: never queued behind agent attempts and gates.
CONTROL_JOBS = frozenset(
    {
        *agent_planner.HANDLERS,  # run_plan
        *plugin_sign_in.HANDLERS,  # plugin_oauth_exchange: a person waits in the wizard
        *agent_triage.HANDLERS,  # run_triage
        *agent_scope.HANDLERS,  # propose_scope
        *scope_requests.HANDLERS,  # scope_feature_request
        *agent_analyst.HANDLERS,  # extract_requirements
        *classify.HANDLERS,  # classify_document
        *llm_tasks.HANDLERS,  # credential_test
        *indexing_jobs.HANDLERS,  # index_codebase
        *document_ingest.HANDLERS,  # ingest_document
        *structured_requirements.HANDLERS,
        *unify_requirements.HANDLERS,
        *brand_designer.HANDLERS,  # brand_logo_ideas
    }
)


def worker_lanes(settings: Settings) -> tuple[Lane, ...]:
    return (
        Lane("orchestrator", ORCHESTRATOR_JOBS, settings.worker_orchestrator_slots),
        Lane("control", CONTROL_JOBS, settings.worker_control_slots),
    )


def harden_process() -> None:
    """09 SC-16: no core dumps and no ptrace attach from same-uid processes (Linux)."""
    if sys.platform != "win32":
        import resource  # POSIX only

        try:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        except (ValueError, OSError):
            log.warning("worker.core_dump_limit_failed")
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            log.warning("worker.set_dumpable_failed", errno=ctypes.get_errno())


def load_keyring(settings: Settings) -> KeyRing | None:
    try:
        keyring = keyring_from_settings(settings)
    except SealingError as exc:
        msg = f"AIFP_MASTER_KEY is unusable: {exc}"
        raise RuntimeError(msg) from exc
    if keyring is None:
        if not settings.is_dev_like:
            msg = "AIFP_MASTER_KEY (or AIFP_MASTER_KEY_FILE) is required for the worker"
            raise RuntimeError(msg)
        log.warning("worker.unseal_disabled", missing="AIFP_MASTER_KEY")
        return None
    if settings.master_public_key is not None:
        # Catch a split deployment early: the api would seal with a key this worker cannot open.
        public = load_public_key(settings.master_public_key.get_secret_value())
        if not keyring.matches(public, settings.master_key_id):
            msg = "AIFP_MASTER_PUBLIC_KEY does not belong to AIFP_MASTER_KEY"
            raise RuntimeError(msg)
    return keyring


# 07 §7.4: release reservations left by crashed calls, every minute, on one worker at a time.
BUDGET_REAPER = MaintenanceTask(
    name="budget_reservations",
    lock_key=0x41494650_0003,
    interval_s=60.0,
    run=budget.release_expired,
)
# 07 §11.1: token_usage rollups from model_usage, every minute (watermark + overlap).
APPROVAL_EXPIRY = MaintenanceTask(
    name="approval_expiry",
    lock_key=0x41494650_0005,
    interval_s=60.0,
    run=orchestrator_approvals.expire,  # 08 §A9: an expired approval counts as a rejection
)
BROKERS = ("wakeups", "job_wakeups")
# 05 §11: deleted projects past their 7-day restore window are queued for purging, hourly.
PROJECT_PURGE = MaintenanceTask(
    name="project_purge",
    lock_key=project_lifecycle.LOCK_KEY,
    interval_s=project_lifecycle.INTERVAL_S,
    run=project_lifecycle.queue_due,
)
# 13 §1.7: Idempotency-Key answers are kept 24 hours.
IDEMPOTENCY_EXPIRY = MaintenanceTask(
    name="idempotency_expiry",
    lock_key=idempotency.LOCK_KEY,
    interval_s=idempotency.EXPIRY_INTERVAL_S,
    run=idempotency.delete_expired,
    routine=True,
)
PREVIEW_EXPIRY = MaintenanceTask(
    name="preview_expiry",
    lock_key=0x41494650_0006,
    interval_s=60.0,
    run=preview_service.expire,  # 08 §D2: a preview lives at most four hours
)
USAGE_ROLLUP = MaintenanceTask(
    name="usage_rollup",
    lock_key=0x41494650_0004,
    interval_s=60.0,
    run=rollup_token_usage,
    routine=True,
)


def sandbox_orphans_task(client: SandboxClient | None) -> MaintenanceTask:
    """Close the sandboxes stopped workers left open (P8): at the worker's start (its first
    maintenance pass), every minute, and once more after a stopping worker handed its jobs
    back. One worker at a time."""

    async def run(session: AsyncSession) -> int:
        return await close_orphans(session, client)

    return MaintenanceTask(
        name="sandbox_orphans", lock_key=0x41494650_0008, interval_s=60.0, run=run, at_stop=True
    )


def signals() -> list[signal.Signals]:
    """The signals that stop the worker gracefully: SIGINT (Ctrl+C), SIGTERM and, on Windows,
    SIGBREAK (Ctrl+Break, the console's other stop key)."""
    found = [signal.SIGINT, signal.SIGTERM]
    sigbreak = getattr(signal, "SIGBREAK", None)
    if isinstance(sigbreak, signal.Signals):
        found.append(sigbreak)
    return found


def install_signal_handlers(loop: asyncio.AbstractEventLoop, stop: Callable[[], None]) -> None:
    """Call ``stop`` on the event loop for each of :func:`signals` (each time: the second one
    hands the jobs back without waiting). Windows event loops have no ``add_signal_handler``;
    there a plain handler hands the call to the loop."""
    for sig in signals():
        try:
            loop.add_signal_handler(sig, stop)
        except (NotImplementedError, RuntimeError, ValueError):
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop))


def integrity_task(store: ObjectStore) -> MaintenanceTask:
    """P8 slice 13: the audit hash chains and the false-pass audit, checked once a day; P10
    slice 9: the chains against their anchors in the object store, and today's anchor."""

    async def run(session: AsyncSession) -> int:
        return await integrity.run_due(session, store)

    return MaintenanceTask(
        name="integrity_checks",
        lock_key=integrity.LOCK_KEY,
        interval_s=integrity.INTERVAL_S,
        run=run,
        routine=True,
    )


def audit_retention_task(settings: Settings, store: ObjectStore) -> MaintenanceTask:
    """09 SC-43: audit entries past AIFP_AUDIT_RETENTION_DAYS are exported, then removed."""
    retention = timedelta(days=settings.audit_retention_days)
    workdir = Path(tempfile.gettempdir())

    async def run(session: AsyncSession) -> int:
        return await audit_retention.prune_due(session, store, retention=retention, workdir=workdir)

    return MaintenanceTask(
        name="audit_retention",
        lock_key=audit_retention.LOCK_KEY,
        interval_s=audit_retention.INTERVAL_S,
        run=run,
        routine=True,
    )


def quota_resume_task(settings: Settings) -> MaintenanceTask:
    """Resume runs a provider usage limit paused once the limit resets, or, on the
    ``claude_session`` backend, once the CLI is signed in with another account."""
    account = None
    if settings.agent_backend == "claude_session":
        secret = settings.claude_session_token
        token = secret.get_secret_value() if secret is not None else None

        async def account() -> str | None:
            return (await session_account_check(token)).account

    async def run(session: AsyncSession) -> int:
        return await quota_resume.resume_due(session, account=account)

    return MaintenanceTask(name="quota_resume", lock_key=0x41494650_0007, interval_s=60.0, run=run)


def build_worker(
    settings: Settings,
    handlers: dict[str, Handler] | None = None,
    *,
    keyring: KeyRing | None = None,
) -> Worker:
    if settings.database_url is None or settings.database_system_url is None:
        msg = "AIFP_DATABASE_URL and AIFP_DATABASE_SYSTEM_URL are required for the worker"
        raise RuntimeError(msg)
    app_engine = create_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )
    system_engine = create_engine(
        settings.database_system_url, pool_size=SYSTEM_POOL_SIZE, max_overflow=0
    )
    system_sessions = create_sessionmaker(system_engine)
    app_sessions = create_sessionmaker(app_engine)
    object_store = create_object_store(settings)
    services: dict[str, object] = {
        "settings": settings,
        # The orchestrator's wake-ups (08 §A6.3); started and stopped by run().
        "wakeups": EventBroker(
            asyncpg_dsn(settings.database_url.get_secret_value()), channel=WAKEUP_CHANNEL
        ),
        # Jobs a person is waiting on (13 §2.15 file reads): started and stopped by run().
        "job_wakeups": EventBroker(
            asyncpg_dsn(settings.database_url.get_secret_value()), channel=JOB_WAKEUP_CHANNEL
        ),
        "object_store": object_store,
        "keyring": keyring,
        "allow_private_provider_urls": settings.allow_private_provider_urls,
        "workspace": WorkspaceService(settings.workspace_root),
        # An export's readiness report (aifp.exports cannot import the scorecard's layer).
        "readiness_reports": scorecard_service.report_files,
        # An export's delivery/ folder: the demo and readiness review of its version.
        "delivery_sources": orchestrator_delivery.gather,
        # The approved transformation dossier's documents in that folder.
        "transformation_documents": transformation_delivery.documents,
    }
    # Organization plugin tools (FR-PLG-03): the caller unseals endpoint tokens with the keyring.
    services["plugins"] = HttpPluginCaller(
        system_sessions=system_sessions,
        keyring=keyring,
        allow_private=settings.allow_private_plugin_urls,
    )
    sandbox = create_sandbox_client(settings.sandbox_backend, settings)
    if sandbox is not None and not sandbox.isolated:
        log.warning("worker.sandbox_unisolated", backend=settings.sandbox_backend)
    if settings.document_parser == "sandbox":
        # 09 SC-26: documents are parsed in the aifp/parser image, never in the worker.
        if sandbox is None or not sandbox.isolated:
            msg = "AIFP_DOCUMENT_PARSER=sandbox needs the sandbox-runner"
            raise RuntimeError(msg)
        services["document_parser"] = SandboxedParser(sandbox, Path(settings.workspace_root))
    sandboxes = (
        SandboxService(
            app_sessions,
            sandbox,
            max_per_org=settings.org_max_concurrent_sandboxes,
            wait_s=settings.sandbox_quota_wait_s,
        )
        if sandbox is not None
        else None
    )
    # Gates and agent exec.* share one service; agents get exec.* only when it is isolated.
    services["sandboxes"] = sandboxes
    # Whether new task attempts must wait for the sandboxes, and how many the host can carry
    # (the orchestrators ask before each tick, aifp.orchestrator.jobs).
    services["sandbox_health"] = SandboxHealth(
        sandbox, sandboxes, reserved=settings.sandbox_reserved_slots
    )
    services["gates"] = GateRunner(
        app_sessions,
        sandboxes,
        store=object_store,
        accessibility_blocking=webaudit.blocking_impacts(settings.gate_accessibility_blocking),
        # An extend project's change held to the extend rules (17 §5.3).
        extend_rules=knowledge_checks.ExtendRules(app_sessions, object_store),
        scanner_image=settings.security_scanner_image or None,
    )
    if sandboxes is not None:  # previews run in the same sandbox backend as the gates
        services["previews"] = preview_service.PreviewManager(
            sessions=app_sessions,
            sandboxes=sandboxes,
            workspace=services["workspace"],  # type: ignore[arg-type]
            public_origin=lambda public_id: (
                f"{settings.preview_scheme}://{public_id}.{settings.preview_domain}"
            ),
        )
    if settings.agent_backend == "claude_session":
        # Task attempts run as Claude Code sessions on the signed-in account, not per-token calls.
        token = settings.claude_session_token
        services["session_backend"] = ClaudeCodeBackend(
            model=settings.claude_session_model,
            oauth_token=token.get_secret_value() if token is not None else None,
        )
        log.info("worker.agent_backend", backend="claude_session")
    if keyring is not None:
        services["playbooks"] = PlaybookLoader()
        # One gateway per worker process: adapters are cached per credential version and the
        # circuit breaker sees every call this worker makes (06 §7.3).
        gateway_args: dict[str, Any] = {
            "sessions": app_sessions,
            "providers": CredentialProviders(
                system_sessions=system_sessions,
                keyring=keyring,
                allow_private_urls=settings.allow_private_provider_urls,
            ),
            "breaker": CircuitBreaker(),
            "call_guard": orchestrator_guards.count_call,  # max_llm_calls_per_run (07 §7.7)
            "reserve_guard": orchestrator_guards.check_role_tokens,  # max_tokens_per_agent_role
        }
        session_backend = services.get("session_backend")
        # With sessions, planning, triage and extraction answer from the session too.
        services["llm_gateway"] = (
            SessionGateway(backend=session_backend, **gateway_args)
            if isinstance(session_backend, ClaudeCodeBackend)
            else LLMGateway(**gateway_args)
        )
    context = JobContext(
        app_sessions=app_sessions,
        services=services,
        system_sessions=system_sessions,
    )
    if handlers is None:
        handlers = dict(HANDLERS)
        if keyring is not None:
            handlers.update(UNSEAL_HANDLERS)
    return Worker(
        handlers=handlers,
        system_sessions=system_sessions,
        context=context,
        maintenance=(
            BUDGET_REAPER,
            USAGE_ROLLUP,
            APPROVAL_EXPIRY,
            PREVIEW_EXPIRY,
            PROJECT_PURGE,
            IDEMPOTENCY_EXPIRY,
            integrity_task(object_store),
            audit_retention_task(settings, object_store),
            quota_resume_task(settings),
            sandbox_orphans_task(sandbox),
            orchestrator_golden.schedule_task(settings),  # the nightly golden build
            integration_pull_task(settings),  # 17 §6 (E8): bound projects kept in sync
        ),
        config=WorkerConfig(
            concurrency=settings.worker_concurrency,
            lease_s=settings.job_lease_s,
            heartbeat_s=settings.heartbeat_s,
            shutdown_grace_s=settings.worker_drain_timeout_s,
            heartbeat_file=HEARTBEAT_FILE,
            express_types=frozenset(workspace_remote.HANDLERS),
            express_slots=settings.worker_express_slots,
            lanes=worker_lanes(settings),
            infra_give_up_s=settings.infra_give_up_s,
        ),
    )


def integration_pull_task(settings: Settings) -> MaintenanceTask:
    """17 §6 (E8): every minute, queue a pull for each bound project not pulled for
    ``AIFP_INTEGRATION_PULL_INTERVAL_MIN`` minutes (0: never)."""
    minutes = settings.integration_pull_interval_min

    async def run(session: AsyncSession) -> int:
        return await integration_service.queue_due_pulls(session, minutes)

    return MaintenanceTask(
        name="integration_pulls", lock_key=0x41494650_000E, interval_s=60.0, run=run, routine=True
    )


async def run(settings: Settings) -> None:
    worker = build_worker(settings, keyring=load_keyring(settings))
    install_signal_handlers(asyncio.get_running_loop(), worker.stop)
    services = worker.context.services
    brokers = [b for name in BROKERS if isinstance(b := services.get(name), EventBroker)]
    for broker in brokers:
        await broker.start()
    job_wakeups = services.get("job_wakeups")
    relay = (
        asyncio.create_task(relay_wakeups(job_wakeups, worker), name="job-wakeups")
        if isinstance(job_wakeups, EventBroker)
        else None
    )
    try:
        await worker.run()
    finally:
        if relay is not None:
            relay.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await relay
        for broker in brokers:
            await broker.stop()


async def relay_wakeups(broker: EventBroker, worker: Worker) -> None:
    """Turn ``job_wakeup`` notifications into an immediate look at the queue."""
    with broker.subscribe(JOB_WAKEUP_KEY) as event:
        while True:
            await event.wait()
            event.clear()
            worker.wake()


def healthcheck() -> int:
    age = heartbeat_age_s(HEARTBEAT_FILE)
    healthy = age is not None and age < HEALTHY_HEARTBEAT_AGE_S
    sys.stdout.write(f"worker heartbeat age: {'unknown' if age is None else f'{age:.1f}s'}\n")
    return 0 if healthy else 1


def main(argv: list[str]) -> int:
    if len(argv) > 1 and argv[1] == "healthcheck":
        return healthcheck()
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    harden_process()
    for key in unknown_env_keys(os.environ):
        log.warning("settings.unknown_env_key", key=key)
    asyncio.run(run(settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
