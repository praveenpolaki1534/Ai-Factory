"""Operator commands (05 §8): ``python -m aifp.manage <command>``.

- ``seed``: insert missing registry and routing seed rows (idempotent).
- ``platform-admin EMAIL``: grant platform-admin rights (``--revoke`` removes them).

Both connect with ``AIFP_DATABASE_SYSTEM_URL`` (``aifp_system``): platform registry rows are not
writable through tenant RLS, and granting platform admin is an operator act, never an API one.
Each command writes an audit row with ``actor_type = 'system'``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from sqlalchemy import func, select

from aifp.agents.definitions import seed_agent_definitions
from aifp.core.db import create_engine, create_sessionmaker
from aifp.core.logging import configure_logging, get_logger
from aifp.core.settings import Settings
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.models import User
from aifp.llm.seed.loader import apply_seed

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m aifp.manage", description="AI Factory Platform operator commands."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed", help="insert missing registry and routing seed rows")
    admin = commands.add_parser("platform-admin", help="grant or revoke platform-admin rights")
    admin.add_argument("email")
    admin.add_argument("--revoke", action="store_true")
    args = parser.parse_args(argv)

    settings = Settings()
    configure_logging(settings.log_level, settings.log_format)
    if settings.database_system_url is None:
        sys.stderr.write("AIFP_DATABASE_SYSTEM_URL is required\n")
        return 2
    if args.command == "seed":
        return asyncio.run(_seed(settings))
    return asyncio.run(_platform_admin(settings, args.email, revoke=args.revoke))


if __name__ == "__main__":
    raise SystemExit(main())
