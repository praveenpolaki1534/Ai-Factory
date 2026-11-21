"""Every periodic task of the worker takes its own advisory lock (P10 slice 18).

A maintenance task runs on one worker at a time by holding a PostgreSQL advisory lock; a worker
that cannot take it skips its turn. The nightly golden build's schedule and the sandbox orphan
cleanup both used ``0x41494650_0008``, so whichever ran second on a worker skipped its turn
whenever another worker held the lock. The worker's own locks (the reaper, the partition
maintenance) count too.
"""

from __future__ import annotations

from collections import Counter

from pydantic import SecretStr

from aifp.core.settings import Settings
from aifp.jobs.worker import PARTITION_LOCK_KEY, REAP_LOCK_KEY
from aifp.main_worker import build_worker


async def test_every_maintenance_task_has_its_own_lock() -> None:
    url = SecretStr("postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none")  # never connected
    worker = build_worker(Settings(database_url=url, database_system_url=url), keyring=None)
    try:
        keys = [task.lock_key for task in worker.maintenance]
        keys += [REAP_LOCK_KEY, PARTITION_LOCK_KEY]
        shared = {hex(key): n for key, n in Counter(keys).items() if n > 1}
        assert shared == {}, [(t.name, hex(t.lock_key)) for t in worker.maintenance]
        assert len(worker.maintenance) >= 10
    finally:
        await worker.system_sessions.kw["bind"].dispose()
