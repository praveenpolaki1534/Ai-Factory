"""Whether new work should wait for the sandboxes (P8 resilience): a dispatch hold.

Starting a task attempt while the sandbox host cannot take more work only burns the attempt: its
gates hit infrastructure errors and the agent's work is done again later. The orchestrator asks
:meth:`SandboxHealth.hold` before it dispatches; while there is a reason, ready tasks stay ready
and the run shows the reason (``summary.dispatch_hold``). The reasons:

- **the runner does not answer**: every request of the last ``UNREACHABLE_AFTER_S`` failed
  (unreachable, 5xx; :class:`aifp.sandbox.runner.RunnerHealth`);
- **no sandbox capacity**: a create of this worker has waited for the runner's capacity for
  ``SATURATED_AFTER_S``, or the runner's own line (``GET /v1/health``, asked at most every
  ``POLL_S``) has a create that waited that long, or an open of this worker has waited that long
  for the organization's sandbox quota (:class:`aifp.sandbox.service.SandboxService`).

Momentary capacity (a create admitted after seconds) holds nothing: an attempt spends most of
its time with the model, not in a sandbox. Only the isolated runner is watched; the local
development backend never holds.

**Task slots** (:meth:`SandboxHealth.task_slots`): the task attempts the sandbox host can carry,
its capacity (``GET /v1/health``) less ``reserved`` sandboxes kept for checkpoint gates and
previews, which unblock whole builds. The orchestrator starts no attempt beyond them across all
organizations (:func:`aifp.orchestrator.jobs.host_limit`): with twelve parallel tasks allowed,
the attempts' sandboxes alone filled a host of twelve and every gate got a 429.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from aifp.core.logging import get_logger
from aifp.sandbox.client import SandboxClient
from aifp.sandbox.runner import RunnerSandbox
from aifp.sandbox.service import SandboxService

log = get_logger(__name__)
UNREACHABLE_AFTER_S = 30.0
UNREACHABLE_FAILURES = 3
SATURATED_AFTER_S = 60.0
POLL_S = 15.0
RUNNING_TTL_S = 2.0  # the running attempts on the host, counted at most this often per worker
UNREACHABLE = "waiting for the sandbox runner to answer again"
NO_CAPACITY = "waiting for sandbox capacity"


class SandboxHealth:
    def __init__(
        self,
        client: SandboxClient | None,
        service: SandboxService | None = None,
        *,
        reserved: int = 0,
        clock: Any = time.monotonic,
    ) -> None:
        self.client = client
        self.service = service
        self.reserved = reserved
        self.clock = clock
        self._usage: dict[str, Any] | None = None
        self._capacity: int | None = None  # the last capacity the runner reported
        self._asked = -POLL_S
        self._running: tuple[float, int] | None = None

    async def hold(self, organization_id: UUID | None = None) -> str | None:
        """Why new task attempts should wait now, or None."""
        client = self.client
        if not isinstance(client, RunnerSandbox):
            return None
        now = self.clock()
        health = client.health
        if (
            health.failing_since is not None
            and health.failures >= UNREACHABLE_FAILURES
            and now - health.failing_since >= UNREACHABLE_AFTER_S
        ):
            return UNREACHABLE
        if health.capacity_since is not None and now - health.capacity_since >= SATURATED_AFTER_S:
            return NO_CAPACITY
        if self.service is not None and organization_id is not None:
            since = self.service.quota_waiting_since(organization_id)
            if since is not None and now - since >= SATURATED_AFTER_S:
                return NO_CAPACITY
        usage = await self._runner_usage(client, now)
        if (
            usage is not None
            and int(usage.get("waiting") or 0) > 0
            and float(usage.get("oldest_wait_s") or 0) >= SATURATED_AFTER_S
        ):
            return NO_CAPACITY
        return None

    async def task_slots(self) -> int | None:
        """The task attempts the sandbox host can carry at once (its capacity less the
        ``reserved`` sandboxes of checkpoint gates and previews, at least one); None when the
        backend is not the runner or its capacity is not known."""
        client = self.client
        if not isinstance(client, RunnerSandbox):
            return None
        await self._runner_usage(client, self.clock())
        if self._capacity is None:
            return None
        return max(1, self._capacity - self.reserved)

    async def running_tasks(self, count: Callable[[], Awaitable[int]]) -> int:
        """The task attempts running on the host (``count``, every organization's), counted at
        most every ``RUNNING_TTL_S`` for all the orchestrators of this worker."""
        now = self.clock()
        if self._running is None or now - self._running[0] >= RUNNING_TTL_S:
            self._running = (now, await count())
        return self._running[1]

    def started(self, n: int) -> None:
        """``n`` attempts were just dispatched: count them until the next count."""
        if self._running is not None and n > 0:
            self._running = (self._running[0], self._running[1] + n)

    async def _runner_usage(self, client: RunnerSandbox, now: float) -> dict[str, Any] | None:
        if now - self._asked >= POLL_S:
            self._asked = now
            self._usage = await client.usage()
            capacity = (self._usage or {}).get("capacity")
            if isinstance(capacity, int) and capacity > 0:
                self._capacity = capacity
        return self._usage
