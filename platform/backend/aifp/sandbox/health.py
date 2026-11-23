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

**Room for new attempts** (:meth:`SandboxHealth.room`, used by
:func:`aifp.orchestrator.jobs.host_limit` across all organizations). Two limits, the lower wins:

- **Sandboxes:** the host's live sandboxes (the runner's own count, ``GET /v1/health``, every
  kind and every worker's) stay below its **task slots** (:meth:`SandboxHealth.task_slots`): its
  capacity less ``reserved`` sandboxes kept for checkpoint gates and previews, which unblock
  whole builds. An attempt dispatched since the runner was last asked counts as one sandbox
  until the next answer, so a burst of ticks cannot overshoot between two answers.
- **Attempts:** the attempts running in every organization stay below the full capacity, so the
  attempts that have not opened their sandbox yet cannot overcommit the host without bound.

Counting attempts alone left the host about half used: in the 10-build load test only 85 of 222
attempts opened a sandbox (lazily, on their first command, 15 to 55 s in), and the requirements,
architecture, review, documentation and database roles almost never do. An attempt past the
task slots that opens a sandbox waits in the runner's line (a 429 is asked again,
:mod:`aifp.sandbox.runner`), and a long wait holds dispatch (above), so borrowing the reserve for
a moment fails nothing. Without the runner's live count (an older runner, or it did not answer)
the attempts are counted against the task slots instead, as before.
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
        self._fresh = 0  # attempts dispatched since the runner last answered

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

    async def room(self, count: Callable[[], Awaitable[int]]) -> int | None:
        """How many more task attempts may start on the host now (``count`` counts the running
        ones, every organization's): the lower of its task slots less its live sandboxes and its
        capacity less the running attempts; at most 0 when full. None when the backend is not
        the runner or its capacity is not known. See the module's "Room for new attempts"."""
        slots = await self.task_slots()
        if slots is None or self._capacity is None:
            return None
        running = await self.running_tasks(count)
        live = (self._usage or {}).get("sandboxes")
        if not isinstance(live, int) or live < 0:
            return slots - running  # no live count: the attempts stand in for their sandboxes
        return min(slots - live - self._fresh, self._capacity - running)

    async def running_tasks(self, count: Callable[[], Awaitable[int]]) -> int:
        """The task attempts running on the host (``count``, every organization's), counted at
        most every ``RUNNING_TTL_S`` for all the orchestrators of this worker."""
        now = self.clock()
        if self._running is None or now - self._running[0] >= RUNNING_TTL_S:
            self._running = (now, await count())
        return self._running[1]

    def started(self, n: int) -> None:
        """``n`` attempts were just dispatched: count them as running until the next count,
        and as holding a sandbox until the runner next answers."""
        if n <= 0:
            return
        self._fresh += n
        if self._running is not None:
            self._running = (self._running[0], self._running[1] + n)

    async def _runner_usage(self, client: RunnerSandbox, now: float) -> dict[str, Any] | None:
        if now - self._asked >= POLL_S:
            self._asked = now
            self._fresh = 0  # the answer counts every sandbox open by now
            self._usage = await client.usage()
            capacity = (self._usage or {}).get("capacity")
            if isinstance(capacity, int) and capacity > 0:
                self._capacity = capacity
        return self._usage
