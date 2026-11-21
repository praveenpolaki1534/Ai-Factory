"""Operator commands (05 §8): ``python -m aifp.manage <command>``.

- ``seed``: insert missing registry and routing seed rows (idempotent).
- ``platform-admin EMAIL``: grant platform-admin rights (``--revoke`` removes them).
- ``false-pass-audit [--since ISO]``: every recorded ``pass`` without its evidence (SM-07,
  :mod:`aifp.gates.audit`), one JSON line each and the count; exit 1 when there is one (for CI).
- ``audit-verify [--anchors]``: check every audit hash chain (09 SC-43,
  :mod:`aifp.iam.audit_chain`): one JSON line per chain (entries, anonymised, breaks) and the
  total; exit 1 when a chain is broken. With ``--anchors``, the chains are also checked against
  the anchors of the last days in the object store (:mod:`aifp.iam.audit_anchors`): one more line
  with the summary and the problems, exit 1 when there is one. Read-only: it writes no audit row
  and no anchor.
- ``golden-build [--organization SLUG_OR_ID]``: start the golden build now
  (:mod:`aifp.orchestrator.golden`), whatever the hour and whether or not it is enabled, after
  recording how earlier golden runs ended; prints the result as JSON, exit 1 when the build could
  not start. The organization defaults to ``AIFP_GOLDEN_BUILD_ORGANIZATION``. A running worker
  builds it.

They connect with ``AIFP_DATABASE_SYSTEM_URL`` (``aifp_system``): platform registry rows are not
writable through tenant RLS, and granting platform admin is an operator act, never an API one.
Each command writes an audit row with ``actor_type = 'system'``. ``golden-build`` finds the
organization that way and does the rest as the application does, in tenant transactions on
``AIFP_DATABASE_URL``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime

from sqlalchemy import func, select

from aifp.agents.definitions import seed_agent_definitions
from aifp.core.db import create_engine, create_sessionmaker
from aifp.core.logging import configure_logging, get_logger
from aifp.core.objectstore import ObjectStore, create_object_store
from aifp.core.settings import Settings
from aifp.gates.audit import false_pass_count, false_passes
from aifp.iam import audit, audit_anchors, audit_chain
from aifp.iam.audit import RequestMeta
from aifp.iam.models import User
from aifp.llm.seed.loader import apply_seed
from aifp.orchestrator import golden
from aifp.workspace.service import WorkspaceService

log = get_logger("aifp.manage")


async def _seed(settings: Settings) -> int:
    assert settings.database_system_url is not None
    engine = create_engine(settings.database_system_url, pool_size=1, max_overflow=0)
    try:
        async with create_sessionmaker(engine)() as session, session.begin():
            report = await apply_seed(session)
            agents = await seed_agent_definitions(session)
            await audit.record(
                session,
                action="registry.seed",
                meta=RequestMeta(),
                actor_id="aifp.manage",
                actor_type="system",
                details={
                    "providers_created": report.providers_created,
                    "models_created": report.models_created,
                    "routing_policy_created": report.routing_policy_created,
                    "agent_definitions_created": agents,
                },
            )
    finally:
        await engine.dispose()
    summary = {**report.__dict__, "agent_definitions_created": agents}
    sys.stdout.write(json.dumps(summary) + "\n")
    return 0


async def _platform_admin(settings: Settings, email: str, *, revoke: bool) -> int:
    assert settings.database_system_url is not None
    engine = create_engine(settings.database_system_url, pool_size=1, max_overflow=0)
    try:
        async with create_sessionmaker(engine)() as session, session.begin():
            user = await session.scalar(
                select(User).where(
                    func.lower(User.email) == email.strip().lower(), User.deleted_at.is_(None)
                )
            )
            if user is None:
                sys.stderr.write(f"no active user with email {email}\n")
                return 1
            user.is_platform_admin = not revoke
            await audit.record(
                session,
                action="user.platform_admin_revoke" if revoke else "user.platform_admin_grant",
                meta=RequestMeta(),
                actor_id="aifp.manage",
                actor_type="system",
                target_type="user",
                target_id=user.id,
            )
    finally:
        await engine.dispose()
    sys.stdout.write(f"{'revoked' if revoke else 'granted'} platform admin: {email}\n")
    return 0


async def _false_pass_audit(settings: Settings, since: datetime | None) -> int:
    assert settings.database_system_url is not None
    engine = create_engine(settings.database_system_url, pool_size=1, max_overflow=0)
    try:
        async with create_sessionmaker(engine)() as session, session.begin():
            findings = await false_passes(session, since)
    finally:
        await engine.dispose()
    for finding in findings:
        sys.stdout.write(json.dumps(finding.as_dict()) + "\n")
    count = false_pass_count(findings)
    sys.stdout.write(json.dumps({"sm_07_false_passes": count}) + "\n")
    return 1 if count else 0


async def _audit_verify(
    settings: Settings, *, anchors: bool = False, store: ObjectStore | None = None
) -> int:
    assert settings.database_system_url is not None
    engine = create_engine(settings.database_system_url, pool_size=1, max_overflow=0)
    anchored = None
    try:
        async with create_sessionmaker(engine)() as session, session.begin():
            reports = await audit_chain.verify_all(session)
            if anchors:
                anchored = await audit_anchors.verify(
                    session, store or create_object_store(settings), today=datetime.now(UTC).date()
                )
    finally:
        await engine.dispose()
    broken = 0
    for report in reports:
        broken += len(report.breaks)
        line = {
            "chain_key": str(report.chain_key),
            "entries": report.entries,
            "anonymised": report.anonymised,
            "breaks": [
                {"chain_seq": b.chain_seq, "problem": b.problem, "detail": b.detail}
                for b in report.breaks
            ],
        }
        sys.stdout.write(json.dumps(line) + "\n")
    sys.stdout.write(json.dumps({"chains": len(reports), "breaks": broken}) + "\n")
    if anchored is not None:
        line = {"anchors": anchored.summary(), "problems": anchored.findings}
        sys.stdout.write(json.dumps(line) + "\n")
        broken += len(anchored.findings)
    return 1 if broken else 0


async def _golden_build(settings: Settings, organization: str | None) -> int:
    assert settings.database_system_url is not None
    value = organization or settings.golden_build_organization
    if not value:
        sys.stderr.write(
            "name the organization: --organization or AIFP_GOLDEN_BUILD_ORGANIZATION\n"
        )
        return 2
    if settings.database_url is None:
        sys.stderr.write("AIFP_DATABASE_URL is required\n")
        return 2
    system = create_engine(settings.database_system_url, pool_size=1, max_overflow=0)
    try:
        async with create_sessionmaker(system)() as session, session.begin():
            org_id = await golden.organization_id(session, value)
    finally:
        await system.dispose()
    if org_id is None:
        sys.stderr.write(f"no organization {value}\n")
        return 1
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0)
    try:
        result = await golden.nightly(
            create_sessionmaker(engine),
            org_id,
            day=golden.today(),
            store=create_object_store(settings),
            workspace=WorkspaceService(settings.workspace_root),
            force=True,
        )
    finally:
        await engine.dispose()
    sys.stdout.write(json.dumps(result, default=str) + "\n")
    started = result.get("started") or {}
    return 0 if started.get("status") == "running" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m aifp.manage", description="AI Factory Platform operator commands."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed", help="insert missing registry and routing seed rows")
    admin = commands.add_parser("platform-admin", help="grant or revoke platform-admin rights")
    admin.add_argument("email")
    admin.add_argument("--revoke", action="store_true")
    audit_cmd = commands.add_parser(
        "false-pass-audit", help="list recorded passes without their evidence (SM-07)"
    )
    audit_cmd.add_argument("--since", type=datetime.fromisoformat, default=None)
    verify_cmd = commands.add_parser(
        "audit-verify", help="check the audit log's hash chains (SC-43)"
    )
    verify_cmd.add_argument(
        "--anchors", action="store_true", help="also check them against the object store anchors"
    )
    golden_cmd = commands.add_parser("golden-build", help="start the nightly golden build now")
    golden_cmd.add_argument("--organization", default=None, help="its slug or id")
    args = parser.parse_args(argv)

    settings = Settings()
    configure_logging(settings.log_level, settings.log_format)
    if settings.database_system_url is None:
        sys.stderr.write("AIFP_DATABASE_SYSTEM_URL is required\n")
        return 2
    if args.command == "seed":
        return asyncio.run(_seed(settings))
    if args.command == "false-pass-audit":
        return asyncio.run(_false_pass_audit(settings, args.since))
    if args.command == "audit-verify":
        return asyncio.run(_audit_verify(settings, anchors=args.anchors))
    if args.command == "golden-build":
        return asyncio.run(_golden_build(settings, args.organization))
    return asyncio.run(_platform_admin(settings, args.email, revoke=args.revoke))


if __name__ == "__main__":
    raise SystemExit(main())
