# 08 — Execution Engine

> **Status:** Approved baseline for Phases 3, 7, 8 · **Owner:** Backend & Platform Leads · **Last updated:** 2026-11-03
> **Depends on:** [03](03_SYSTEM_ARCHITECTURE.md) (canonical names, ADR-003/004/005/006/008) · [00 §3](00_INDEX.md#3-shared-conventions-normative-for-all-documents) (gate result v2, limits) · [04](04_AGENT_ARCHITECTURE.md) (roles, runtime loop, planner)
> **Owned elsewhere:** DDL and the job-claim SQL ([05](05_DATABASE_DESIGN.md)) · endpoints ([13](13_API_SPECIFICATION.md)) · container hardening flags, egress allowlist policy, human RBAC ([09](09_SECURITY_ARCHITECTURE.md)) · host setup ([12](12_DEPLOYMENT_ARCHITECTURE.md)) · budgets ([07](07_TOKEN_OPTIMIZATION.md)) · migration equivalence thresholds ([15](15_MIGRATION_ENGINE.md)).

This document has five parts:
- **A** the orchestration engine: how runs and tasks progress durably;
- **B** the quality-gate engine: how "done" is proven;
- **C** sandboxes: where code runs;
- **D** live preview;
- **E** technology adapters: how the engine stays stack-agnostic.

---

# Part A — Orchestration engine [P3]

## A1. Components (`aifp.orchestrator`, `aifp.workspace`, `aifp.jobs`)

| Component | Responsibility |
|---|---|
| `RunService` | Creates `execution_runs` (validates mode, pins agent definition versions, snapshots settings and budgets), enqueues `run_orchestrate`. |
| `Planner` | Invokes the `orchestrator` role (04 §10), validates and inserts the task graph. |
| `RunOrchestrator` | Per-run control loop (A6). Owns run state transitions, the ready set, dispatch, completion handling, phase advancement, checkpoints. |
| `TaskExecutor` | Handles `task_execute` jobs: creates the `agent_executions` attempt, prepares the worktree and sandbox, runs `AgentRuntime` (04 §7), commits, runs the task's own gates, reports back. |
| `GateRunner` | Executes gates (Part B) and writes `quality_gate_results`, `test_runs`, `test_results`. |
| `LeaseManager` | File leases (`file_leases`) and job lease heartbeats. |
| `WorkspaceService` | Git operations: baseline, run branch, worktrees, commits, merges, tags, diffs, restore. The only code that writes to workspace git. |
| `CheckpointService` | Tags and `project_versions` rows (A16). |
| `ApprovalService` | `approvals` lifecycle (A12). |
| `EventEmitter` | Writes `run_events` in the caller's transaction, followed by `NOTIFY` (03 §10). |
| `Reaper` | Expires leases, recovers lost jobs, cleans worktrees and sandboxes (A14, C10). |

Design rule: **all orchestration state lives in PostgreSQL rows plus the git workspace.** No in-memory state is required to resume. Each transition is a short transaction that (1) locks the row(s), (2) checks the expected current state, (3) writes the new state, and (4) emits events.

## A2. Run lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued: POST execute / analyze / plan / feature / modernize / migrate
    queued --> running: run_orchestrate claimed
    running --> waiting_approval: blocking run-level approval (plan, budget_overrun)
    waiting_approval --> running: approved
    waiting_approval --> cancelled: plan rejected
    waiting_approval --> budget_exhausted: budget_overrun rejected / expired
    running --> paused: pause requested and drained
    paused --> running: resume
    running --> budget_exhausted: limit reached and policy = stop
    budget_exhausted --> running: budget raised + resume
    running --> completed: final_validation passed
    running --> failed: unrecoverable (see A2.2)
    queued --> cancelled
    running --> cancelled: cancel requested and drained
    paused --> cancelled
    budget_exhausted --> cancelled
    completed --> [*]
    failed --> [*]
    cancelled --> [*]
```

### A2.1 State classes

| Class | States | Scheduling | Resumable |
|---|---|---|---|
| Active | `queued`, `running` | Yes | — |
| Suspended | `waiting_approval`, `paused`, `budget_exhausted` | No new tasks; in-flight attempts finish (or are stopped, see A10/A11) | Yes |
| Terminal | `completed`, `failed`, `cancelled` | No | No. A **continuation run** (`parent_run_id`) can start from the last checkpoint |

A worker or platform crash is **not** a run state. The run stays `running` and is recovered automatically (A14). This is how AS-07 is satisfied.

### A2.2 Failure reasons (`execution_runs.failure_reason`)

`planning_failed` (validator rejected 3 times) · `all_blocked` (no ready or running tasks, non-terminal tasks remain, triage found no unblock path) · `mandatory_gate_failed` (a final mandatory gate failed after the debug loop) · `wall_clock_exceeded` (8 h default) · `baseline_unusable` (Mode B/C import or baseline failed irrecoverably) · `internal_error` (an invariant was violated; incident logged).

## A3. Task lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending: inserted (plan or dynamic)
    pending --> ready: all hard deps completed (or skipped) ∧ condition true
    pending --> skipped: condition false / deselected
    pending --> blocked: a hard dependency failed or blocked
    ready --> running: slot + file leases acquired, task_execute enqueued
    running --> completed: report accepted ∧ own gates pass ∧ merged
    running --> retrying: attempt failed, attempts remain, retry budget remains
    retrying --> ready: retry_at reached
    running --> waiting: human_input / approval / change_request
    waiting --> ready: answered / approved / change merged
    waiting --> blocked: question timeout / approval rejected / follow-up failed (task-level)
    waiting --> completed: its merge conflict was resolved and merged (A15.3)
    running --> failed: attempts exhausted / non-retryable
    running --> blocked: stagnation (fingerprint repeat)
    running --> cancelled
    pending --> cancelled
    ready --> cancelled
    retrying --> cancelled
    waiting --> cancelled
    completed --> [*]
    failed --> [*]
    blocked --> [*]
    skipped --> [*]
    cancelled --> [*]
```

| Status | Meaning | UI label |
|---|---|---|
| `pending` | Dependencies not satisfied yet | Pending |
| `ready` | Runnable; waiting for a concurrency slot or a lease | Pending (queued) |
| `running` | Attempt in progress (agent loop, commit, own gates, merge) | Running |
| `waiting` | Suspended on `wait_reason ∈ {human_input, approval, change_request, provider_unavailable}` | Waiting |
| `retrying` | Previous attempt failed; backoff timer until `retry_at` | Retrying |
| `completed` | Merged into the run branch with own gates passing | Completed |
| `failed` | Attempts or retry budget exhausted, or a non-retryable error | Failed |
| `blocked` | Cannot proceed: dependency failed/blocked, stagnation, unanswered question, rejected task approval | Failed (blocked) |
| `skipped` | Condition false, deselected, or skipped by a maintainer (13 §2.11) | Skipped |
| `cancelled` | Run cancelled, or task removed by re-plan | Cancelled |

**Propagation:** when a task becomes `failed` or `blocked`, all transitive dependents with `hard` edges become `blocked` (reason `dependency_<status>:<key>`). The exception is a dependent whose condition is `on_failure`, which becomes eligible instead (A13). Requirements linked only to blocked tasks get `impl_status = blocked` at final validation.

**Reopening:** `failed` and `blocked` are terminal for the scheduler. Only two paths bring such a task back, outside the diagram's transitions:
- the manual retry (13 §2.11) moves it to `ready`;
- a re-plan (04 §10.5) moves it to `pending`.

**Manual skip** (13 §2.11, P3 slice 16), also outside the diagram:
- **Which tasks.** A maintainer may end any task that is not running and not finished as `skipped`: `pending`, `ready`, `retrying`, `waiting`, `failed` or `blocked`. A mandatory task needs `force` and a reason.
- **Effect.** Dependents blocked because of it go back to `pending`, since a skip satisfies hard edges. Its open questions and pending task approvals are cancelled.

Either way, the dependents it blocked go back to `pending`. A re-plan that removes a task cancels it, or leaves a failed one as it is, and makes it non-mandatory.

## A4. Project status derivation

`projects.status` is updated in the same transaction as run phase changes:

| Run event | `execution_runs.phase` | `projects.status` |
|---|---|---|
| Run created / analysis tasks running | `analyzing` | `analyzing` |
| Planner running / awaiting plan approval | `planning` | `planning` |
| Architecture + DB design completed, graph inserted | `architecture_ready` | `architecture_ready` |
| Any implementation task running (pre-first integration checkpoint) | `developing` | `developing` |
| Integration checkpoint gates running | `integrating` | `integrating` |
| Test-layer tasks / verify gates running | `testing` | `testing` |
| Any `debug` task running during verify | `debugging` | `debugging` |
| Review / security tasks running | `reviewing` | `reviewing` |
| Run `completed` | — | `completed` |
| Run `failed` | — | `failed` |
| Run `paused` / `waiting_approval` / `budget_exhausted` | unchanged | `paused` |
| Run `cancelled` | — | Status before the run if the project had completed runs, otherwise `created` |

The phase is the **furthest** phase whose tasks are currently running, with `debugging` taking precedence while a debug task is active. Phases never move backwards except into `debugging`.

## A5. DAG model and insertion

- Tasks are stored in `execution_tasks` (key, role, task_type, status, priority, owned_paths, read_paths, gates, requirement keys, condition, attempt_count, max_attempts = 3, retry_at, wait_reason, estimate, base_commit, merged_commit).
- Edges are stored in `task_dependencies(task_id, depends_on_task_id, kind)` with `kind ∈ {hard, order, on_failure}`:
  - `hard`: data/semantic dependency from the planner;
  - `order`: a serialization edge added by validator rule V4 (04 §10.3). Treated like `hard` for readiness, but failure of the predecessor does **not** block the successor;
  - `on_failure`: the successor becomes ready only if the predecessor failed (used by dynamically inserted debug tasks).
- Plan validation (04 §10.3) runs before insertion. The graph, the edges and `run.plan_ready` are inserted in **one transaction**.
- **Dynamic insertion** by code (no planner call): debug tasks (B5), change-request follow-ups (04 §9.3), dependency micro-tasks, conflict-resolution tasks (A15), `final_validation`. Each emits `task.created` with a `cause`.
- Critical-path length is precomputed per task from `estimate.complexity` (s = 1, m = 2, l = 4) and used for prioritisation.

## A6. Scheduling

### A6.1 Jobs (queue in Postgres, claim SQL in 05)

| Job type | Created by | Lease | Notes |
|---|---|---|---|
| `run_orchestrate` | RunService | 60 s, heartbeat 15 s | One per active run. Its holder is that run's orchestrator. Re-claimed on expiry. |
| `task_execute` | RunOrchestrator | 60 s, heartbeat 15 s | One per attempt; `dedupe_key = task_id:attempt_no` |
| `gate_run` | RunOrchestrator | 60 s, heartbeat 15 s | Integration / checkpoint / final gates |
| `ingest_document`, `index_codebase`, `import_repository`, `export_project` | api / orchestrator | 60 s | See 03 §8, 14 |
| `preview_start`, `preview_stop` | api | 60 s | Part D |
| `reap` | cron in worker (every 60 s, advisory-locked) | — | A14, C10 |

Claim ordering requirement (implemented in 05's claim query): `priority DESC`, then **least-active organization first** (count of running `task_execute` jobs per org), then `run_after ASC`. This gives approximate fair share between tenants without a separate scheduler service.

**Since P10 slice 1 (E10.1):** within one claim the turns interleave. After `priority`, a job's turn is its organization's running `task_execute` count plus its place among that organization's ready jobs. So a claim takes each organization's first job before anyone's second, and an organization that queued many jobs first no longer fills a whole claim ahead of another's single job. Only each organization's first jobs are ranked, from an index (05 §5.1, rev 0035).

### A6.2 Concurrency limits (admin-configurable)

| Scope | Default |
|---|---|
| Running tasks per project (all runs) | 4 |
| Running tasks per organization | 8 |
| Active runs per project | 1 (feature/modernize runs queue behind an active build) |
| Async agent slots per worker process | 16 (`AIFP_WORKER_CONCURRENCY`; orchestrators and control jobs have lanes of their own) |
| Sandboxes per organization / per project | 6 / 3 (C11) |
| Running tasks on the sandbox host (all organizations) | new attempts start while the host's live sandboxes stay below its capacity less `AIFP_SANDBOX_RESERVED_SLOTS` (4), and the running attempts below its capacity |

**P8 resilience.** An organization's running-task slots are shared max-min fair between its running runs (each gets up to an equal share of what they want; what one does not need goes to the others; an odd slot goes to the run with fewer tasks running, then the older one), decided under the organization's dispatch lock. Task attempts also start only while the sandbox host has room (`SandboxHealth.room`, P10 slice 22). Two limits apply and the lower wins:
- **Sandboxes:** the runner's live sandboxes (`GET /v1/health`, every kind and every worker's) stay below its capacity less the sandboxes kept for checkpoint gates and previews. An attempt dispatched since the runner last answered counts as one sandbox until the next answer.
- **Attempts:** the attempts running in every organization stay below the full capacity.

An attempt opens its sandbox only on its first command, and many roles never run one. So counting sandboxes rather than attempts lets the host fill. An attempt that borrows the reserve for a moment waits in the runner's line; a long wait holds dispatch. Without the runner's live count, the attempts are counted against the capacity less the reserve. Worker lanes (`aifp.jobs.worker.Lane`) give the run orchestrators (`AIFP_WORKER_ORCHESTRATOR_SLOTS`, 32) and short control jobs (planning, triage, scope, classification, indexing: `AIFP_WORKER_CONTROL_SLOTS`, 6) slots of their own, so they never starve agent attempts and checkpoint gates, nor are starved by them.

### A6.3 Orchestrator tick

The loop is driven by `LISTEN run_wakeup` (`NOTIFY` on task completion, approvals, answers, cancel/pause) with a **2 s poll fallback**.

**Implementation status (P3 slice 19).**
- **The listener.** Each worker process has one listener (`aifp/events/broker.py`, the SSE broker's class on another channel). It reconnects with backoff, and wakes every run when it reconnects.
- **The orchestrator loop** (`run_orchestrate`) subscribes to its run. It clears the run's event before each tick and waits for it, or for the 2 s poll, between ticks; ticks are at least 50 ms apart.
- **Wake-ups.** `service.wake` sends the run id when a task's outcome, an approval, an answer, a cancel or a pause commits. A run that is not ticking ignores it, and another run's wake-up does not wake this one.
- **The poll** stays as the fallback. It drives the tick's timers (retry backoff, the cancel grace, question, approval and lease expiries) and covers a listener that is disconnected.

```python
async def tick(run_id: UUID) -> None:
    async with tx() as db:
        run = await db.lock_run(run_id)                          # SELECT ... FOR UPDATE
        if run.status not in {"running"}:
            return await handle_suspended(run)                   # paused / waiting_approval / budget_exhausted / terminal
        if run.cancel_requested_at:
            return await begin_cancellation(run)                 # A10
        if run.pause_requested_at:
            return await begin_drain(run)                        # A11

        await apply_attempt_results(run)        # completed task_execute/gate_run jobs → task transitions, propagation, events
        await promote_retrying(run, now())      # retrying ∧ retry_at <= now → ready
        await promote_pending(run)              # deps satisfied → evaluate condition → ready | skipped
        await check_budget_state(run)           # 07: may move run to waiting_approval / budget_exhausted
        await check_wall_clock(run)             # > max wall-clock → cancellation path with failure_reason

        slots = min(project_slots(run), org_slots(run))
        for task in ready_tasks(run, order_by=("critical_path DESC", "priority DESC", "created_at ASC")):
            if slots == 0:
                break
            if not await leases.try_acquire(task):              # A7: glob-overlap check vs active leases in project
                continue                                         # stays ready; retried next tick
            await enqueue_task_execute(task)                     # dedupe on task_id:attempt_no
            await set_status(task, "running"); slots -= 1

        await maybe_run_checkpoint(run)          # all tasks of a checkpoint group completed → gate_run job (A15)
        await advance_phase(run)                 # A4
        if all_terminal(run.tasks):
            await finalize(run)                  # final_validation outcome → completed | failed
        elif nothing_running_or_ready(run):
            await triage_blocked(run)            # planner triage (04 §10.1) → re-plan, questions, or failed(all_blocked)
```

**`triage_blocked` (P3 slice 11, 04 §10.5).** A failing mandatory task triggers a triage round when the run is stuck or when 30% of the tasks at one dependency depth failed or blocked. The run does not fail while a round is pending; the round's re-plan may reopen, replace or remove tasks. A run that is still stuck afterwards fails with `all_blocked`, with the last triage in `execution_runs.error`.

Invariants checked on every tick (violations raise `internal_error` and pause the run):
- no two `running` tasks in a project hold intersecting leases;
- every `running` task has exactly one non-terminal `agent_execution`;
- every `completed` task has a non-null `merged_commit` that is an ancestor of the run-branch head.

## A7. Leases and heartbeats

### A7.1 Job leases
- A claim sets `locked_by = worker_id`, `lease_expires_at = now() + 60 s`. The holder heartbeats every 15 s.
- When a lease expires, the `Reaper` makes the job claimable again and records `lost_count += 1`. The next claimer runs the job's **recovery path** (A14).

### A7.2 File leases (`file_leases`)
- Granted at dispatch for the task's `owned_paths` globs (plus integrator-granted paths). Mode is exclusive. `expires_at` tracks the `task_execute` job lease (renewed by its heartbeat).
- Acquisition: in one transaction, lock the project's lease set (`pg_advisory_xact_lock(hash(project_id))`), test glob intersection against active leases (`released_at IS NULL AND expires_at > now()`), insert.
- Glob intersection is conservative: two globs intersect if one's literal prefix is a prefix of the other's, or if they share a literal file path. False positives only serialise work; they never corrupt it.
- Leases are released on task terminal status, or when the attempt ends with `waiting`. A waiting task re-acquires on resume.
- The ToolGateway enforces leases on every write (04 §8.2). Because parallel tasks also work in **separate worktrees**, leases prevent *merge-time semantic conflicts*. They are not needed to prevent concurrent file corruption.

## A8. Retries, backoff and escalation

| Attempt | Tier / effort | Context additions | Backoff before it |
|---|---|---|---|
| 1 | Role default (04 §4.1) | — | — |
| 2 | Same tier and effort | `failure_digest`: error class, fingerprint, gate blockers, evidence excerpts, last diff summary | 10 s + jitter |
| 3 | **Escalated once**: `t1→t2`, `t2→t3`, `t3→t3` with higher effort (per definition `escalation`) | digest of attempts 1–2 | 60 s + jitter |

- **Retry budget:** retries (attempts 2 and 3) may spend at most 30% of the task's token budget (00 §3.5). An exhausted retry budget means `failed`, with no further attempts.
- **Infrastructure failures** (`provider_transient` after adapter retries, `sandbox_unavailable`, `worker_lost`) do not consume attempts, and the time of an attempt that ended in one is not charged to the task total (§A9). They back off 30 s, 60 s, 2 min, 4 min, then every 5 min (±25%), and give up only after `AIFP_INFRA_GIVE_UP_S` (1 hour) of such failures in a row, marking the task `failed` with `error_class = infra_exhausted` and a message saying how long. `last_error` carries the streak (`infra_since`, `infra_retries`, `retry_in_s`); any other outcome, or a manual retry, starts it over. Before an attempt is given up this way, its gates that hit infrastructure trouble run again within the attempt (after 30 s and 90 s). A job whose handler raises `TransientInfraError` (a sandbox backend unreachable, at capacity or that lost a sandbox) is deferred the same way without counting the delivery (`aifp.jobs.queue.defer`), and is `dead` (`infra_timeout`) only after the same hour. While the sandboxes cannot take more work (the runner does not answer, or creates wait a minute for its capacity), the orchestrator holds dispatch: ready tasks stay ready and `summary.dispatch_hold` says why.
- **Error fingerprint:** `sha256(error_class | gate_type | normalize(top_error_message) | sorted(failing_test_ids))`. `normalize` lowercases, replaces numbers, hex IDs, UUIDs, timestamps, temp paths and line/column numbers with placeholders, and collapses whitespace.
- **Stagnation:** the same fingerprint on **2 consecutive attempts** (or 2 consecutive debug cycles of the same gate) stops retrying immediately. The task becomes `blocked` with `needs_human_input`, and a `triage_report` is attached. Paying for a third identical failure is not allowed.

## A9. Timeouts

| Scope | Default | On expiry |
|---|---|---|
| Single exec command | 15 min (install/build 20 min) | Process group killed; `exec` record `timed_out` |
| Single LLM call (streaming) | 10 min of inactivity | Adapter error `provider_transient` |
| Agent attempt wall-clock | 45 min | Attempt `failed` / `turn_limit`-equivalent (`attempt_timeout`) |
| Task total (all attempts) | 2 h | Task `failed` |
| Run wall-clock | 8 h | Cancellation path; run `failed` / `wall_clock_exceeded` |
| Approval | 7 days | Treated as rejected |
| Human question | 72 h | Task `blocked`; requirements `needs_human_input` |
| Sandbox lifetime / preview idle | 4 h / 30 min | Sandbox stopped (C10) / preview stopped (D2) |

**Implementation status (P3 slices 15 and 24).** The attempt wall clock is checked before each model call (`attempt_timeout`, a counted failure, 07 §7.7a). The run wall clock, approvals and questions were built earlier. The run's model-call limit (07 §7.7) pauses the run with `paused_reason = call_limit`.

The task total (slice 24, `aifp/orchestrator/tasktime.py`, 07 §7.7b) is the summed wall clock of the task's executions, measured against `execution_tasks.timeout_s`. Time between attempts does not count.

**An outage does not count (P10 slice 20).** Each tick records when it ran in `execution_runs.summary.ticked_at`, written at most once a minute. A tick that finds the last one more than 10 minutes ago knows nothing could work on the run in between: the host was asleep or every worker was down. It moves `started_at` past that gap, as a resume does, and emits `run.clock_paused` with the gap. Only the part of the gap after `started_at` counts, so a resumed run is not credited twice. A 10-build load test lost every run to `wall_clock_exceeded` when its host slept for 22 hours in the middle of the builds.
- An attempt is given the time left, and its loop guard stops it with `task_timeout` when that runs out before its own 45 minutes.
- A task with no time left fails when the attempt is claimed, and a failure that would retry fails the task instead.
- `task_timeout` is terminal: the task is `failed` and triage may take it over.
- A manual retry adds at least 45 minutes beyond the time used, and a re-planned change gets a fresh 2 hours.

## A10. Cancellation

1. The API sets `execution_runs.cancel_requested_at` and notifies `run_wakeup`.
2. The orchestrator stops dispatching. It marks queued `task_execute` jobs `cancelled`, and pending/ready/retrying/waiting tasks `cancelled`.
3. For each running attempt it sets `agent_executions.cancel_requested_at`. `AgentRuntime` checks this before every LLM call and tool call (04 §7.2).
4. In-flight LLM streams are aborted client-side. Usage is settled from the partial usage the provider returned. Otherwise the reservation is settled at the estimate with `usage_estimated = true` (07).
5. In-flight execs: `POST /v1/sandboxes/{id}/exec/{exec_id}/kill` sends SIGTERM to the process group, then SIGKILL after 10 s.
6. Grace period of 30 s. Attempts still not acknowledged are force-marked `cancelled`. Their worktrees are discarded (`git worktree remove --force`; the attempt branch is kept 7 days for forensics), and their leases are released.
7. Task sandboxes and run-started services are destroyed. A user-started preview is left running.
8. Run → `cancelled`. Completed and merged work remains on the run branch, and the last checkpoint tag is untouched.

## A11. Pause and resume

| Mode | Behaviour |
|---|---|
| `pause` (default, soft) | No new dispatch. Running attempts finish their **current attempt**, including commit, own gates and merge. The run becomes `paused` when nothing is running. |
| `pause_now` | Like cancellation steps 3–6 for running attempts, but tasks return to `ready` and attempts are marked `cancelled` (not counted). The run becomes `paused` immediately after drain. |
| `resume` | Run → `running`. Waiting tasks keep waiting. Ready tasks are dispatched on the next tick. The project status is recomputed (A4). |

## A12. Approvals

| `approval_kind` | Raised when | Scope | Blocks | On reject / expiry |
|---|---|---|---|---|
| `plan` | After validation, if `project.settings.require_plan_approval` (default **on** for `modernize`/`migrate`/`feature`, **off** for `build`) | Run | All dispatch | Run `cancelled` (`plan_rejected`); the user may edit and re-plan |
| `budget_overrun` | A project or run budget reaches 100% with policy `pause_for_approval` (07) | Run | All dispatch; in-flight attempts are stopped at their next reservation | Run `budget_exhausted` |
| `destructive_db_change` | A migration in the task diff contains drop table/column, type narrowing, `TRUNCATE`, or unbounded `DELETE`/`UPDATE`. Detected by the adapter's migration analyser (Alembic op AST, SQL parse) on projects with a baseline or existing data | Task | Merge of that task | Task `blocked`; the `database` role may propose a non-destructive alternative via re-plan |
| `deployment` | Any `deployment_jobs` request [P9] | Task | That job | Job not executed |
| `external_side_effect` | A tool call would reach a non-sandbox target (real payment, email or webhook endpoints). **Disallowed by default in v1**; requires an org setting plus per-call approval | Task | That call (the task waits) | The call returns `is_error: denied` |
| `network_egress` | An exec needs egress beyond the adapter's allowlist profile (C8) | Task | That exec | Exec denied; the agent must find an offline alternative |
| `dependency_major_upgrade` | Modernize mode upgrades a dependency across a major version (batched at plan time when known) | Task or plan | Merge of that task | Task `skipped`; the change report lists it |

Approvals are persisted in `approvals`, surfaced as `approval.requested` / `approval.decided` events, and decided only by users with the permission defined in 09. Each approval stores the exact payload shown to the approver (diff excerpt, budget numbers) and its hash. Approving a payload that changed since display is rejected.

**Implementation status (P3 slice 13): the `plan` approval** (`aifp/orchestrator/approvals.py`, API 13 §2.13).
- **When it is asked.** After the planner validates a graph: a `plan` run waits before it completes, and a build run waits before its first dispatch.
- **Whether it is required.** The project setting `require_plan_approval` decides, else the organization's, else the default: on for `feature`/`modernize`/`migrate` (run kind or project mode), off for `build`.
- **Plan runs.** A build run made from a completed plan run is not asked again.
- **Waiting.** The run is `waiting_approval` and the project shows `paused`.
- **The payload.** `details` holds the plan version, its tasks and checkpoints; `payload_sha256` is its hash. An approve request carrying another hash is refused (`409`).
- **Decisions.** Approve: the run continues. Reject: the run is cancelled with `plan_rejected`. Both are audit-logged.
- **Expiry and finished runs.** An approval past its deadline (7 days) expires through a worker maintenance task, because a suspended run has no orchestrator ticking. It counts as a rejection (`plan_approval_expired`). A finished run's pending approvals are cancelled.
- **Skipping it** (P3 slice 17). `/execute` `options.skip_plan_approval` skips the default requirement. It cannot skip one set explicitly in the project or organization settings (`409 approval_required`).
- **Re-plans** (P3 slice 18). A triage re-plan of a run that needs plan approval is a `plan` approval too, with `details.replan = true` (04 §10.5).
  - Approve applies the diff if it still fits the graph, else `409`.
  - Reject or expiry lets the run go on without it; the run is not cancelled.
- **Not yet:** the kinds other than `plan` and `budget_overrun`.

**Implementation status (P3 slice 14): the `budget_overrun` approval** (`aifp/orchestrator/budgets.py`, 07 §7.6b).
- **When it is asked.** A project budget with policy `pause_for_approval` refuses a call (or `downgrade_tier` finds no cheaper tier), or the tick finds it used up before it plans or dispatches. There is one pending approval per run.
- **Waiting.** The run is `waiting_approval`; the refused task waits for the approval, and its attempt is not counted. Running attempts are refused at their next reservation and wait too.
- **Without an approval path.** Policy `stop`, or the organization budget, makes the run `budget_exhausted` at once.
- **The payload.** The budget, the spend, the run's spend, the tasks done and left, an estimate to completion and a suggested increase.
- **Decisions.** Maintainers decide (`project:approve_budget_overrun`). Approve needs `increase_usd`, which raises the limit; the run continues. Reject or expiry: `budget_exhausted`, and a resume after a raise continues it.

## A13. Conditional tasks

`execution_tasks.condition` (JSON) is evaluated when all dependencies are terminal:

| Condition | True when |
|---|---|
| `{"on_gate_failed": {"task": "<key>", "gate": "<gate_type>"}}` | That gate's latest result for that task or checkpoint is `fail` |
| `{"on_mode": ["modernize", "migrate"]}` | The run's mode is listed |
| `{"if_stack_has": "e2e"}` | Some selected adapter declares the capability |
| `{"if_requirement_in_scope": "REQ-012"}` | The requirement is in scope (not `wont` or deselected) |
| `{"if_artifact": "openapi_spec"}` | An artifact of that type exists for the run |
| `{"all": [...]}` / `{"any": [...]}` | Boolean composition |

False → `skipped`. Skipped tasks satisfy `hard` edges, so downstream tasks proceed.

## A14. Recovery

The only sources of truth are Postgres and the git workspace. Every recovery path is idempotent.

| Failure | Detection | Recovery |
|---|---|---|
| Worker dies during `task_execute` | Job lease expiry; the re-claimed job finds the task's current execution still `running` | The execution is marked `interrupted` / `worker_lost`. Uncommitted writes in the attempt worktree are saved as a `[wip]` commit on the attempt branch. A **continuation** (same attempt number, not counted as a retry) resumes in that worktree with a digest of the interrupted work in L6 (14 §12.2). The first 2 losses of an attempt are free; the third is a counted `worker_lost` infra retry (task → `retrying` with infra backoff, fresh worktree). If the worktree is gone, the continuation starts fresh and the digest says so. LLM costs already incurred stay in `cost_records` ("failed request cost"). |
| Worker dies during merge | `task_execute` re-claimed in the `merging` step | Compare the run-branch head with `execution_tasks.merged_commit`. If the merge commit exists and is recorded, finish the status transition. If it exists but is not recorded, record it. If absent, redo the merge (A15). Merges are recorded **before** the status change (two-step write). |
| Worker dies in `run_orchestrate` | Lease expiry | The next claimer re-runs `tick()` from DB state. All tick steps are idempotent. |
| `api` restart | Clients disconnect | SSE clients reconnect with `Last-Event-ID` and are backfilled from `run_events` (03 §10). No run impact. A request cut off mid-way either did not commit or committed without its answer reaching the client; repeated with its `Idempotency-Key` it is processed once (13 §1.7, P8 slice 10). |
| Full platform restart (AS-07) | Workers start, leases expired | All `running` runs resume. Completed tasks stay completed (their merges are on the run branch). In-flight attempts are recovered as above. Agents see prior work through execution summaries and task reports (14). |
| `sandbox-runner` restart | Health check fails, then recovers | **Built (P10 slice 14):** the runner keeps no state across a restart, so it does not adopt containers. With `AIFP_SANDBOX_RUNNER_ID` set, every container it starts is labelled `aifp.runner` (the runner) and `aifp.boot` (that process). The first reaper pass of the next process removes the earlier process's containers, running and unexpired; other runners' and unlabelled ones wait for their expiry. A command in flight fails with `SandboxUnavailableError` (infrastructure, retried). The client's next request finds the sandbox lost (404) and opens a new one. Destroying a sandbox the runner does not know also removes its database sidecar and network by name. |
| Postgres restart / failover | Connection errors | Workers retry with backoff. Job leases may expire, which leads to the recovery paths above. |
| Provider outage | Adapter circuit breaker open (06) | Router uses a fallback model. Without one, attempts get `provider_transient` infra backoff; after an hour of it in a row the task fails (`infra_exhausted`). |

**Fencing.** Only the task's current execution may apply an outcome. A worker that stalled long enough for its job to be re-claimed is replaced. It stops at its next turn, and it never merges, records an outcome or removes the worktree.

**Implementation status (P3 slice 9).** The worker-loss row and fencing are built in the task executor (`aifp/agents/executor.py`) and `WorkspaceService.resume_worktree` / `commit_wip`:
- an `agent.interrupted` event is emitted for each loss;
- `agent_executions` records `attempt_kind = continuation`, `continues_agent_execution_id` and `wip_commit`;
- a continuation whose work is all in the `[wip]` commit merges that commit.

**Since P3 slice 12:**
- **Worker dies while landing an attempt.** A landing receipt is written on the agent execution once the task's own gates pass: the validated report (`output`) and the attempt commit. When the job comes back to an execution with a receipt, it does not run the model again. It finishes the landing:
  - **merge:** the merge commit is recorded on the task (`merged_commit`) in the merge-lock transaction, before any status change. That is the two-step write. A merge that is recorded, or that git shows on the run branch's first-parent line, is not repeated; one that is missing is redone;
  - **artifacts** are stored once per execution, and **memory writes** of the same content are no-ops;
  - **the outcome** applies once.

  A merge left half done in the run worktree (`MERGE_HEAD`, a stale `index.lock`) is undone first; every writer of that worktree holds the project's merge lock.
- **The outcome was applied but the execution was never closed.** The returning job closes it to match the task (`reported`, `needs_human_input`, `failed` or `cancelled`) and removes the worktree.
- **Jobs whose deliveries ran out** (`dead`) are settled by the tick (`aifp/orchestrator/recovery.py`), using a partial index on dead jobs (05 rev 0011):
  - **`task_execute`:** if its workers were lost, an uncounted infrastructure retry (after an hour of them in a row, `infra_exhausted`); if its handler kept failing, the task fails at once and triage takes over (04 §10.5). An execution with a landing receipt is kept, so the retried job lands it.
  - **`gate_run`:** its checkpoint fails. A pass is never claimed without evidence.
  - **`run_plan`:** the run fails with `planning_failed`, instead of the planner being queued again on every tick.
  - **`run_triage`:** its round ends (`job_dead`).

**Since P8 slice 7 (E8.4):**
- **The worker survives the database going away.** An error while claiming or doing periodic work no longer ends the worker: it logs `worker.loop_failed` and tries again, waiting longer each time, up to 30 s. A failed heartbeat no longer stops that job's later heartbeats (`job.heartbeat_failed`), so a long job keeps its lease through a short outage. If the outcome of a job cannot be recorded (`job.outcome_unrecorded`), the job stays `running`. The reaper then delivers it again once its lease expires, and the handlers are idempotent for that.
- **Version jobs delivered again** (`version_checkpoint`, `version_restore`, 13 §2.16) do nothing twice:
  - the version a job records carries `stats.job_id`, which a later delivery looks for under the project lock;
  - a restore keeps the head it started from in `refs/aif/jobs/<job id>`. A delivery after git moved `main` but before the database committed reuses that restore commit instead of making a second one.
- **Since P8 slice 9, the other jobs:**
  - `export_build` records its end only while the export is still `running`, so one delivery finishes it: one status event, one rebuild check;
  - `export_rebuild` does not run again once its export has a result, and records a result once;
  - `gate_run` was already safe: it acts only while its checkpoint is `running` at the job's cycle;
  - `purge_project` and `purge_organization` check that the purge is still due, so a second run finds nothing to do.

Not yet: the sandbox-runner reconciliation.

Idempotency keys: `task_execute` is `task_id:attempt_no`; each side-effect step inside an attempt is `(agent_execution_id, step_no)`; merges record `(task_id, merged_commit)`; checkpoints are unique on `(project_id, tag)`.

## A15. File ownership, worktrees and merges (ADR-008)

### A15.1 Git layout per project workspace

| Ref | Purpose | Mutability |
|---|---|---|
| `aif/baseline` (tag) | Imported user sources, Mode B/C | **Immutable.** Never rewritten, deleted or force-moved |
| `main` | Accepted project state | Fast-forwarded only on run completion (or explicit restore) |
| `aif/run/<run_no>` | Run branch; base = `main` head at run start | Append-only (merge commits) |
| `aif/task/<run_no>/<task_key>/a<n>` | Attempt branch in worktree `worktrees/<task_id>-a<n>`. Git cannot nest refs under the existing branch `aif/run/<run_no>`, so attempt branches use the `aif/task/` prefix | Discarded after merge or failure (kept 7 days) |
| `aif/cp/<run_no>/<name>` (tag) | Checkpoints (A16) | Immutable |

### A15.2 Attempt lifecycle

1. `base_commit` = run-branch head at dispatch, so all merged dependencies are included.
2. `git worktree add worktrees/<task_id>-a<n> -b aif/task/<run_no>/<task_key>/a<n> <base_commit>`.
3. The agent writes inside the worktree. The sandbox mounts the worktree at `/workspace`.
4. On a valid report, WorkspaceService commits with message `"[<role>] <title>\n\nTask: <task_id>\nAttempt: <n>\nAgent-Execution: <agent_execution_id>"` and author `AI Factory <role> <agents@aifactory.invalid>`.
5. Own gates run against the attempt commit (Part B).
6. **Merge** into the run branch under a per-project merge lock: fast-forward if possible, otherwise `git merge --no-ff -X patience`.
7. Record `merged_commit`, release leases, and mark the task `completed` (two-step write; see A14).

### A15.3 Conflicts

- **Lockfiles and generated files** (adapter-declared: `package-lock.json`, `pnpm-lock.yaml`, `uv.lock`, `poetry.lock`, `composer.lock`, generated API clients) are never merged textually. The merge takes the run-branch version, then the integrator's deterministic `adapter.install_cmd()` / regeneration step rewrites them and commits.
- **Other textual conflicts:** abort the merge, keep the attempt branch, and insert a `conflict_resolution` task (`integrator`, `task_type = integrate`) with both diffs and the conflict hunks. The original task becomes `waiting` (`wait_reason = change_request`) and completes when the resolution merges. Repeated conflicts on the same paths (two or more) trigger re-plan triage (04 §10.1).

**Implementation status (P3 slice 10).**
- **On a conflicting merge.** The executor aborts the merge and keeps the attempt branch. It stores the report and diff, and inserts `resolve-<task>-a<n>` (`integrator`, `integrate`, cause `conflict_resolution`). That task owns the task's paths plus the conflicting ones and runs the task's gates. Its spec carries the attempt's diff (up to 6,000 characters) and the conflicting paths.
- **Completion.** The task waits (`change_request`). It completes (`waiting → completed`) with the resolution's merge commit and its own report, and gets its execution summary.
- **A conflicting resolution** is a counted failure: it retries on the newer run-branch head.
- **Repeated conflicts (P3 slice 11).** A resolution that keeps failing ends `failed` and blocks the original task. That brings the run to triage (04 §10.5), which may re-plan the affected tasks.
- **Not yet:** the lockfile and generated-file rule, and a triage trigger on the second conflict itself rather than on the resolution's failure.

### A15.4 Integration checkpoints
When all tasks listed in a checkpoint's `after` set complete, the orchestrator enqueues `gate_run` on the run-branch head in a **fresh** sandbox with the checkpoint's gates (default: `install`, `compile`, `db_migration`, `backend_start`, `frontend_start`, `integration_tests`). On pass it creates the checkpoint tag and a `project_versions` row. On fail it enters the self-correction loop (B5) scoped to the checkpoint.

### A15.5 Protecting user sources
- The baseline tag is protected in WorkspaceService. Any operation that would move or delete it raises an error.
- `main` is never force-updated. **Restore** creates a new commit on `main` whose tree equals the chosen checkpoint, after auto-creating a `pre_restore` checkpoint. History is preserved.
- Exports and diffs can always compare `aif/baseline`, any checkpoint, any run head and `main`.

## A16. Checkpoints

| `project_versions.kind` | Created | Tag |
|---|---|---|
| `baseline` | Repository/ZIP import | `aif/baseline` |
| `integration` | Integration checkpoint passed | `aif/cp/<run_no>/<name>` |
| `run_final` | Run `completed` (then `main` fast-forwarded) | `aif/cp/<run_no>/final` |
| `manual` | User action | `aif/cp/manual/<seq>` |
| `pre_restore` | Before a restore | `aif/cp/pre-restore/<seq>` |

Each row stores the commit SHA, run, label, a gate summary (statuses of the gates run at that checkpoint) and the memory revision (14).

## A17. Event emission

- Events are written in the **same transaction** as the state change they describe (03 §10), with a minimal payload (IDs, old/new status, short summary). Large content is referenced by ID.
- Orchestration event types: `run.created`, `run.plan_ready`, `run.status_changed`, `run.phase_changed`, `run.triage_requested`, `run.triaged`, `run.replanned` (04 §10.5), `run.clock_paused` (§A7: `gap_s`, `since`), `task.created`, `task.status_changed`, `task.lease_acquired`, `task.lease_released`, `task.committed`, `agent.step`, `agent.tool_call`, `agent.message` (truncated), `llm.usage`, `gate.started`, `gate.completed`, `approval.requested`, `approval.decided`, `budget.warning`, `budget.exhausted`, `project.checkpoint_created`, `sandbox.*`, `preview.*`, `log.lines` (batched ≤ 10 lines or 250 ms).
- Consumers (SSE, analytics rollups) must be idempotent on event ID. Ordering is by event ID within a project.

---

## A18. Implementation status (P3 slice 1)

**Done** (`aifp/orchestrator/`):
- **Pure core:**
  - `states.py`: A2/A3 transitions, plus `running → ready` for `pause_now`.
  - `globs.py`: the A7.2 intersection rule.
  - `fingerprint.py`: the A8 error fingerprint.
  - `plan.py`: 04 §10.3 rules V1, V2, V4 and V8, and A5 critical paths.
  - `scheduler.py`: A3 readiness for `hard`/`order`/`on_failure` edges, A13 conditions (unknown keys are false), propagation, and dispatch by critical path, then priority, then plan order, within free slots and active leases.
- **`service.py`:** run creation (`run_no` under the project row lock, one non-terminal run, idempotency key), plan insertion with events, cancel/pause/resume requests, the A8 attempt outcomes, and the manual retry. The manual retry reopens dependents that were blocked by the retried task.
- **`tick.py`:** one transaction per tick under the run row lock and the project lease lock.
  - Cancellation waits a 30 s grace period for running attempts, then forces them.
  - The wall clock goes through the cancellation path and ends `failed`.
  - A4 phases and project status are derived from running task types.
- **`jobs.py`:** `run_orchestrate`.

**Decisions:**
- **Run failure without final validation.** Until `final_validation` exists, a run whose tasks are all terminal fails with `all_blocked` when any mandatory task did not complete. A run without a plan stays `running` in phase `planning`.
- **Dispatch dedupe key.** It is `task_id:attempt_no:infra_retry`, so an infrastructure retry of the same attempt can be dispatched again.
- **Lock order.** Run row first, then the run's tasks in `(created_at, id)` order. The manual retry follows the same order.
- **Limits.** The A6.2 limits (4 running tasks per project, 8 per organization) are code defaults for now.

**Not yet:**
- `task_execute` (E3.3);
- LISTEN wake-ups (2 s polling for now; they arrived in P3 slice 19, §A6.3);
- approvals and questions with their timeouts;
- budget-state checks in the tick;
- the A6.3 invariant self-check;
- lost `task_execute` recovery and worktrees (E3.5);
- checkpoints and gates (Part B);
- triage of stuck runs.

## A19. Implementation status (P3 slice 2, workspace)

**Done:** `aifp/workspace/service.py` (`WorkspaceService`):
- **Layout:** `{AIFP_WORKSPACE_ROOT}/{org}/{project}/repo`, `…/worktrees/<task_id>-a<n>` per attempt, and `…/worktrees/_run-<n>`, which keeps the run branch checked out for merges.
- **Operations:**
  - the repository with an initial empty commit on `main`;
  - the run branch from `main`;
  - attempt worktrees at the run-branch head; re-adding an attempt resets it, as the A14 recovery requires;
  - commits with the A15.2 message and a per-role author (`AI Factory <role>`); an attempt with no changes produces no commit;
  - merges: fast-forward, otherwise `--no-ff -X patience`; a conflict is aborted cleanly and reported with its file list;
  - diff and log;
  - annotated checkpoint tags, which are immutable and limited to `aif/cp/` and `aif/baseline`.
- **Git environment:** no terminal prompt, no system or global config, repository hooks disabled, `core.autocrlf=false`, and `core.longpaths=true`.

**Notes:**
- Attempt branches use `aif/task/…`, because git cannot hold both the branch `aif/run/1` and `aif/run/1/<key>/a1`.
- Git's worktree code on Windows still hits the 260-character path limit, so development hosts need a short workspace root. Production roots are short Linux paths.

**Not yet:**
- the merge lock in the database (the in-process lock covers one worker; the task executor adds a `pg_advisory_lock`);
- lockfile and generated-file merge rules (A15.3);
- conflict-resolution tasks;
- fast-forwarding `main` on run completion, and restore;
- `project_versions` rows for checkpoints;
- the 7-day branch clean-up.

## A20. Implementation status (P3 slice 3, task executor)

**Done:** `aifp/agents/executor.py` handles `task_execute`.
- **Before the attempt:**
  - **Stale jobs:** a job whose task is no longer `running` at that attempt and infrastructure-retry count does nothing.
  - **Execution record:** an `agent_executions` row pinned to the definition version, playbook sha256 and manifest version.
  - **Worktree:** prepared at the run-branch head, with `base_commit` and `worktree_ref` recorded on the task.
  - **Leases:** file leases are renewed every 20 s.
- **Outcomes** (§A8, §A15.2):
  - **A completed report:** commit, merge under the project's advisory merge lock, then complete the task with `merged_commit`. The report and the diff are stored as `task_artifacts`.
  - **No changes:** a task that owns paths but changed nothing completes at its base commit.
  - **Counted failures:** a `partial`/`blocked`/`failed` report, `no_report`, `turn_limit`, `output_invalid` and refusals. Each gets an error fingerprint. Since slice 10, a merge conflict is not one of them; it gets a conflict-resolution task (§A15.3).
  - **Waiting:** `human.ask` adds a `human_questions` row and sets the task `waiting` (`human_input`). Since slice 10, `task.request_change` creates follow-up tasks and sets `waiting` (`change_request`) until they merge (04 §9.3).
  - **Not counted:** provider trouble and budget denials go to the infrastructure backoff.
- **Afterwards:** the execution row gets its tokens (summed from `model_usage`), cost, route and context manifest, and the worktree is removed (its branch is kept).

**Not yet:**
- `conflict_resolution` and change-request follow-up tasks (built in P3 slice 10);
- lost-attempt recovery (`worker_lost`, `wip_commit`) (built in P3 slice 9);
- the gates after a merge (Part B);
- the budget-policy reaction to `budget_denied` (it is treated as an infrastructure retry for now).

# Part B — Quality gates engine [P3 basic, P8 complete]

## B1. Gate runner flow

```
gate request {scope: task|checkpoint|final, gate_type, commit, project, run}
  ├─ resolve adapter command(s) for gate_type (Part E)
  ├─ ensure sandbox (fresh for checkpoint/final; the task sandbox for task scope) with services (db) up
  ├─ exec with streaming logs → sandbox_execs row + archived log
  ├─ collect report artifacts (junit xml, vitest/jest json, coverage, audit json) → task_artifacts
  ├─ parse → TestReport / findings (adapter.parse_test_report, scanner parsers)
  ├─ compute status from evidence ONLY (B3)
  ├─ optional t1_light summary prose for humans (never affects status)
  └─ persist quality_gate_results (gate result v2 JSON) + test_runs/test_results → gate.completed event
```

## B2. Gate catalogue

Blocking defaults per mode: **B** = build, **M** = modernize/feature, **C** = migrate. ✓ blocking · W warn-only · — not used.

| `gate_type` | How it is executed | Evidence | Scope | B / M / C |
|---|---|---|---|---|
| `requirements_coverage` | Computed from `requirement_links` (B4) | Coverage table artifact | final | ✓ / ✓ / ✓ |
| `install` | `adapter.install_cmd()` with egress proxy (C8) | exit code, log | task, checkpoint, final | ✓ / ✓ / ✓ |
| `compile` | `adapter.compile_cmd()`: `tsc --noEmit`, `python -m compileall` (+ `mypy` if configured), `php -l` over changed files, `dotnet build`, `mvn -q compile` | exit code, diagnostics | task, checkpoint | ✓ / ✓ / ✓ |
| `db_migration` | Fresh DB service → `migrate_cmd()` up to head; for reversible migrations, a down-1/up roundtrip. M/C: also against a snapshot of the baseline schema/data | exit codes, schema dump diff | task, checkpoint | ✓ / ✓ / ✓ |
| `backend_start` | Start `dev_cmd()` service; `runtime_probe()` succeeds within 90 s | probe result, startup log | task, checkpoint | ✓ / ✓ / ✓ |
| `frontend_start` | Start the frontend dev server; HTTP 200 on `/` within 90 s | probe result, log | task, checkpoint | ✓ / ✓ / ✓ |
| `unit_tests` | `test_cmd(scope=unit)` with a JUnit reporter | parsed report | task, checkpoint, final | ✓ / ✓ / ✓ |
| `api_tests` | `test_cmd(scope=api)` against a started backend + DB | parsed report | task, checkpoint, final | ✓ / ✓ / ✓ |
| `integration_tests` | `test_cmd(scope=integration)` with the full service composition | parsed report | checkpoint, final | ✓ / ✓ / ✓ |
| `e2e_tests` | Playwright in the `playwright` service image against the composed app | parsed report, traces/screenshots | final | ✓ if planned, else `not_run` → W / ✓ if existing e2e / W |
| `accessibility`, `performance` | The built web app served as for `e2e_tests` (one origin, `FRONTEND_DIST`, the administrator seeded) and audited once for both gates by the runner's browser companion (`POST /v1/sandboxes/{id}/audit`): it signs in, follows the links of the app's navigation (at most 10 main pages, plus the sign-in page) and on each page runs axe-core (vendored in the runner, MPL-2.0, injected offline; WCAG 2.x A/AA and best-practice rules) and measures navigation timing (TTFB, DOMContentLoaded, load), LCP and CLS (`PerformanceObserver`) and the JS and CSS transferred. `accessibility` groups violations by rule and impact with pages, selectors and help URLs and fails only on the impacts in `AIFP_GATE_ACCESSIBILITY_BLOCKING` (`critical`); `performance` compares each page with named budgets (`aifp/gates/webaudit.py`) and only warns. At a build's checkpoints both are advisory (never blocking), and an audit that cannot run is `not_run` with its reason and never fails a checkpoint. Their results are kept in the run's summary (`web_gates`; the stored gate types are CHECK-constrained) and served by `GET /gates` with the others | grouped violations, per-page timings | final (with `e2e_tests` in a release of an approved scope), test runs | W / W / W |
| `regression_tests` | M/C: the **baseline** test suite (existing tests plus characterization tests) run on the new head; results compared with the recorded baseline results | per-test diff vs baseline | checkpoint, final | — / ✓ / ✓ |
| `security` | Dependency audit (`npm audit --json`, `pip-audit -f json`, `composer audit --format=json`, `dotnet list package --vulnerable --format json`), secret scan (gitleaks), SAST (semgrep with pinned offline rulesets), plus `security` role findings (04 §11.6); the command allowlist is in 09. **Built (P4 slice 28):** the platform's credential rules over the tracked files, and `pip-audit` / `npm audit` where the sandbox has egress; an audit that cannot run makes the gate at most `warn` | scanner JSON + findings | final (task scope for auth-related modules) | ✓ critical/high / ✓ / ✓ |
| `code_review` | `code_review` role on the task or checkpoint diff (04 §11.5). **Built (P4 slices 23–24):** task reviews added by plan rule V9 for implementation tasks sized `m` or `l` and, whatever their size, for tasks that touch a risk class (`aifp/orchestrator/risk.py`: authentication, permissions, payments, secrets, existing data, files, external calls; the review task carries the classes in `spec.risk` and its goal, and at the 200-task limit the lowest-risk reviews are dropped first); at a checkpoint the gate is the run's task reviews at their latest verdicts | findings + reviewed diff hash | task (≥ m complexity), final | ✓ / ✓ / ✓ |
| `build` | `adapter.build_cmd()` in production mode (e.g. `npm run build`, `dotnet publish -c Release`) | exit code, artifact sizes | final | ✓ / ✓ / ✓ |
| `runtime` | Compose db → migrate → backend (prod mode) → frontend (built assets served); smoke probes on health endpoints; `browser.check` on key routes with zero uncaught console errors. **Built (P4 slice 22):** db → migrate → backend in production mode, repeated health probes, and failure lines in the server log; the frontend and browser parts follow in P7 | probe results, console log | final | ✓ / ✓ / ✓ |
| `equivalence` | Replay characterization (golden-master) requests against the target and diff with normalisation rules; thresholds in 15 | diff report | checkpoint (module), final | — / — / ✓ |
| `visual_parity` (P6 UI slice 4) | A migration that keeps the source's UI: the frontend started as in development, each page the source showed opened at the same path by the browser companion and measured, and compared with the source's measurement (page background, text colour and font, header colours and height within 4 px, content width within 10%, main heading, buttons, fields, every label); one blocker per differing screen with both values and the source's picture | measured outlines, differences | final | — / — / ✓ (same UI only) |

Mode policy can tighten defaults (e.g. org setting "e2e mandatory"). Loosening a ✓ gate requires an org-admin setting and is recorded on the run.

**Implementation status of `frontend_start`, `build` and the React/Vite adapter (P4 slice 17).**

- **Stacks.** A project has at most one backend stack, at the root of the worktree, and at most one frontend stack, at the root or in `frontend/`, `web/`, `client/` or `ui/` (`aifp/adapters`). A backend in a subdirectory is not detected yet, and neither is more than one frontend.
- **`react-vite-ts`** (`aifp/adapters/react_vite.py`): detected by a `package.json` that depends on both `react` and `vite`. Commands: `npm ci`, `npx --no-install tsc --noEmit -p .`, `npm run build`, `npx --no-install vitest run` with a JUnit report, and `npm run dev -- --host 127.0.0.1 --port <port> --strictPort`. `--no-install` keeps a missing tool a failure instead of a download.
- **Images.** Each adapter names its sandbox image (`python312`, `node22`). The worker's client keeps one sandbox per work directory and image, so a project's backend and frontend commands run in different containers over the same workspace; both are destroyed together.
- **`install` and `compile`** run once per stack, each in its directory; the gate fails when either fails.
- **`frontend_start`** starts the frontend's dev server in its directory and expects `GET /` to answer 200 within the probe time.
- **`build`** runs the frontend's production build and records `dist_files` and `dist_bytes`. A `dist/` the gate created is removed afterwards, so build output never reaches the repository.
- Without a frontend, both gates are `not_run`. In a frontend-only project the backend gates are `not_run` and `unit_tests` runs the frontend's suite.
- **Verified** with a frontend whose scripts are plain Node programs, on the local backend and in a real `node22` container through the live runner.
- **Verified with a real Vite project (slice 18):** `test_a_real_vite_project_installs_checks_tests_starts_and_builds` runs `install` (through the allowlisting proxy to the npm registry), `compile` (`tsc`), `unit_tests` (`vitest`, JUnit report parsed), `frontend_start` (the Vite dev server) and `build` (`vite build`) for a React + TypeScript project in the `node22` image; all pass, and only the source is merged.
- **Install without a lockfile (slice 18):** `npm install` when there is no `package-lock.json`, `npm ci` when there is. The FastAPI adapter has no install command without a `requirements.txt`.
- **Never committed (slice 18):** every project repository carries the platform's patterns in `.git/info/exclude` (`node_modules/`, `__pycache__/`, `*.pyc`, `.venv/`, `.pytest_cache/`, `.aifp-*`), shared by all its worktrees, so what gates and tools leave behind is not staged even when the project has no `.gitignore`. Existing repositories get the patterns on their next use.

**Implementation status of `api_tests` and `integration_tests` (P4 slice 16).**

- The adapter names the suites (`test_cmd(scope)`, `has_tests(root, scope)`). For FastAPI: `tests/api` and `tests/integration`; the unit suite is the rest of `tests` and no longer includes those two directories. A project without the directory reports `not_run`.
- `api_tests`: a new database with the migrations applied (where the backend has a database service), the dev server started and healthy, then the suite with the server's address in `APP_BASE_URL`. A server that does not become healthy fails the gate with the blocker `api-start`; a failing migration with `start-migrate`. The server is stopped afterwards.
- `integration_tests`: the suite with the migrated database and no server. "The full service composition" is the database only until other sidecars exist.
- Both need a passing `compile`, store a `test_runs` row with their `suite_kind` and their `test_results`, and count toward requirement coverage through the same markers as unit tests.

**Implementation status of `db_migration` (P4 slice 12).**

- The adapter says how to migrate (`TechnologyAdapter.migration(root)`): for FastAPI, Alembic when `alembic.ini` exists, with the database URL in `DATABASE_URL`. Without migrations the gate is `not_run`.
- The gate runs three commands, each a recorded exec: up to head, down one revision, up to head again. A step that exits non-zero fails the gate with a blocker named after the step (`db_migration-upgrade`, `-downgrade`, `-reapply`) and the tail of its output; a timeout is `error`.
- **Node (slice 33).** Express and NestJS projects migrate with Prisma (`prisma` in `package.json` and `prisma/migrations/`: `npx --no-install prisma migrate deploy`) or Knex (`knex` and a `knexfile.*`: `knex migrate:latest` and `knex migrate:down`); Prisma wins when both are present. Prisma has no downgrade, so the gate applies twice and records `metrics.downgrade = "unsupported"`. Neither tool runs on the SQLite stand-in (`Migration.sqlite = False`): without a database service the gate is `not_run` with that reason, and the start gates start the server without a schema.
- It needs a passing `compile` and runs before `unit_tests`.
- **The database** (since slice 13) is a new empty PostgreSQL database in the sandbox's sidecar when the backend is the container runner; the URL is rewritten for the stack's driver (`postgresql+psycopg://` for FastAPI). On the local development backend, which has no database service, it is a new SQLite file in the workspace, removed afterwards; there, dialect-specific DDL is not proven. `metrics.database` says which was used (`postgres` or `sqlite`). The schema dump diff and the Mode B/C baseline snapshot are not built.

## B3. Status computation rules (non-negotiable)

1. `pass` ⇔ the command executed **and** `exit_code == 0` **and**, for test gates, the parsed report shows `tests_total ≥ 1` with `failures + errors == 0`.
2. `fail` ⇔ the command executed and (`exit_code ≠ 0` or `failures + errors > 0` or blocking findings exist).
3. `not_run` ⇔ the command was not executed (prerequisite gate failed, no tests collected, gate inapplicable). For a **mandatory** gate, `not_run` is treated as blocking at final validation.
4. `error` ⇔ infrastructure failure (sandbox OOM-killed, runner lost, timeout caused by host contention). `error` is retried under the infra policy (A8) and **never** handed to the debugging agent as a code problem.
5. `warn` ⇔ the command passed, but only non-blocking findings exist (warning-severity review/security findings, flaky tests, coverage below target).
6. **Flaky tests:** a failing test is re-run once in isolation. If it then passes, the gate is `warn` with `metrics.flaky_tests`, and a follow-up is recorded. At **final** validation, a flaky test must pass on 2 consecutive full runs, or the gate stays `warn` and the test is listed in the delivery report.
7. A gate result's `status` is set by code from evidence. An LLM may write `blockers[].summary` and the human summary, nothing else.
8. Test counts shown anywhere (UI, reports, delivery) come from `test_runs` / `test_results` rows parsed from report artifacts, never from agent reports.

## B4. Requirements coverage and `impl_status`

```
for each in-scope requirement R (priority must/should/could):
  impl_tasks  = completed tasks linked to R (requirement_links kind=implemented_by)
  test_links  = tests linked to R (kind=verified_by, via test annotations or the testing report mapping, then confirmed in test_results)
  passed      = test_links whose latest result at final is passed
  if any linked task blocked or waiting(human_input):        R.impl_status = blocked | needs_human_input
  elif impl_tasks and test_links and passed == test_links:   R.impl_status = implemented
  elif impl_tasks:                                           R.impl_status = partial      # code exists, verification incomplete
  else:                                                      R.impl_status = not_implemented
gate requirements_coverage:
  fail  if any `must` ∉ {implemented}
  warn  if any `should` ∉ {implemented} or any `could` not_implemented
  pass  otherwise
```

Test-to-requirement linking: generated tests carry a marker (`@pytest.mark.req("REQ-012")`, `// @req REQ-012` in a test title or comment). The adapter's report parser extracts markers, and they are joined to `test_results`. An unlinked test counts toward its gate but not toward coverage.

**Implementation status (P4 slice 8).** Built in `aifp/requirements/coverage.py` and `aifp/gates/markers.py`:

- In scope: `functional` requirements and acceptance criteria that are `draft` or `confirmed` and not `wont`.
- Python markers are read from the test files with `ast` on the function, its class and the module's `pytestmark`; a parametrised case uses its function's markers. TypeScript markers are not read yet.
- Test evidence is the latest result of each marked test at the commit the gate validates. A passing test without a completed task leaves the requirement `not_implemented`.
- The gate runs no command, so it has no exec evidence; its result carries the totals and one blocker per `must` or `should` that is not implemented. With no in-scope requirement it is `not_run`.

## B5. Self-correction loop

Applies to gate failures at **checkpoint and final scope**. Task-scope gate failures are attempt failures (04 §12).

```python
async def correct(gate: GateRequest) -> LoopOutcome:
    cycle, last_fp = 0, None
    while True:
        result = await gate_runner.run(gate)
        # Stop precedence reused verbatim from the CLI reflex loop (docs/loop.md):
        if result.status == "pass":                                  return LoopOutcome.threshold_reached
        if result.status == "warn" and not result.blocking:          return LoopOutcome.no_major_issues
        if await run_stop_requested(gate.run_id):                    return LoopOutcome.user_stop
        fp = fingerprint(result)
        if fp == last_fp:                                            return LoopOutcome.stagnation
        if not await budget.can_afford_debug_cycle(gate.run_id):     return LoopOutcome.budget_exceeded
        if cycle >= MAX_DEBUG_CYCLES:  # 3 (00 §3.5)                 return LoopOutcome.iteration_limit
        if result.status == "error":   # infra: retry under A8 without debugging
            await infra_backoff(gate); continue
        debug_task = insert_debug_task(gate, result,                 # role=debugging, kind=on_failure edge
                                       grants=suspected_paths(result) | code.related(result.affected_files))
        await wait_for_terminal(debug_task)                          # merged fix or failure
        cycle, last_fp = cycle + 1, fp
```

| Stop reason | Gate final status | Run consequence |
|---|---|---|
| `threshold_reached` | `pass` | Continue |
| `no_major_issues` | `warn` | Continue; warnings in the delivery report |
| `user_stop` | last status | Run paused or cancelled per the user's action |
| `stagnation` | `fail` | Mandatory gate: affected requirements `blocked`; run `failed` (`mandatory_gate_failed`) unless the gate is non-mandatory |
| `budget_exceeded` | `fail` | Budget policy (07): `waiting_approval` or `budget_exhausted` |
| `iteration_limit` | `fail` | As for stagnation |

**Implementation status (P3 slice 25): debug-task grants** (`aifp/orchestrator/grants.py`).
- **Suspects:** the files the failing gates' blockers name, at the gated commit: `file`/`path`, the file of a `test_id`, and paths in summaries and excerpts (stack frames match by suffix).
- **Neighbours,** most linked first: what the suspects import, read from git at the gated commit (the index may lag the last merge); naming-convention test pairs, both ways; and what imports them, from the run's code index.
- **Bounds:** only paths the plan owns, never protected or secret files, at most 30, suspects first. When no file is named, the grants stay the plan's owned paths.
- **The task:** the grants become the debugging task's owned paths (exact files, so its code context includes them in full), and its spec carries `suspected_paths`.

Debug tasks follow the **Canonical Regression-First Policy** (aif-fix). Each attempt must (1) re-run the failing check and confirm it fails (`pre_fix_exec_ref`), (2) apply the smallest fix, and (3) re-run the same check and confirm it passes (`post_fix_exec_ref`). Only then are dependent gates re-run. A report without both refs is rejected (04 §11.4).

## B6. "Never claim a pass" rules

- No UI element, API field, report or export shows `passed` without a `quality_gate_results` row whose status was computed per B3.
- A run cannot reach `completed` unless every mandatory gate for its mode has a `pass` or `warn` result **on the final commit**. Results on earlier commits do not carry over.
- Delivery summaries list `not_run` gates explicitly, with the reason.
- Generated test files that were never executed are reported as "not executed", not as coverage.

---

## B7. Implementation status (P3 slice 5)

**Done:** `aifp/gates/runner.py` (`GateRunner`) runs the `install`, `compile`, `unit_tests` and `backend_start` gates.
- **Status from evidence only (B3):**
  - `pass` needs exit code 0 and, for tests, a parsed JUnit report with at least one test and no failures or errors;
  - `not_run` covers a missing sandbox backend, a missing adapter, a failed prerequisite (`compile`), no tests collected, and installs on an unisolated backend;
  - `error` covers timeouts.
- **Records:** every command is a `sandbox_execs` row. Every result is a gate result v2 row bound to its commit, plus `test_runs` and `test_results` rows for test gates.
- **In the executor:** the task's own gates run on the attempt commit before the merge (§A15.2 step 5).
  - A `fail` is a counted failure. Its fingerprint uses the gate type, the first blocker and the failing tests, and the gate results go into `last_error` for the next attempt.
  - An `error` is an infrastructure retry.

**Not yet:** the remaining gate types, checkpoint and final scopes, flaky re-runs, coverage, gate summaries by a model, and the debugging loop (B5).

## B8. Implementation status (P3 slice 6: checkpoints and self-correction)

**Done:** `aifp/orchestrator/checkpoints.py`.
- **When gates run.** A plan checkpoint with gates is validated on the run-branch head once its `after` tasks are done; `final` waits until every task is done. The tick enqueues a `gate_run` job, one checkpoint at a time per run in the plan's order (they all validate the run's one worktree), and state is kept in `execution_runs.summary.checkpoints`. A gate that already passed on the same commit at a checkpoint of the run (compile, unit/API/integration tests, starts, build, migrations, contract, security) is not run again: its pass is stored for this checkpoint citing the same evidence.
- **Pass.** Every gate passes or warns: an immutable tag `aif/cp/<run_no>/<name>` and a `project_versions` row (`integration`, or `run_final`). For `final`, `main` is also fast-forwarded (never forced), the project's current version is set, and the run's `checkpoint_end_id` is filled.
- **Fail (§B5).** A debugging task is inserted, carrying the gate evidence. It is granted the plan's owned paths and runs the failed gates as its own task gates. The checkpoint reruns after the task merges.
  - **Stop conditions:** the same failure fingerprint as the previous cycle (stagnation), three cycles, or a debugging task that does not complete.
  - **Result:** the run fails with `mandatory_gate_failed`.
- **Not run.** A mandatory gate that could not run (no sandbox, no adapter) fails the checkpoint. A pass is never claimed without evidence (§B6).
- **Error.** The job retries under the infrastructure policy.
- **Run completion.** A run whose final checkpoint has gates completes only after that checkpoint passed. Build plans from the planner get the final gates `compile`, `unit_tests` and `backend_start` unless the planner chose others. Plans whose final checkpoint has no gates complete as before.

**Not yet:**
- the regression-first evidence refs for debugging reports (they need `exec.*` on an isolated sandbox);
- budget checks between cycles;
- warm-up of a fresh sandbox per checkpoint, which needs the container runner;
- the requirements-coverage gate;
- run-level `user_stop` handling inside a running gate job.

# Part C — Sandboxes [P3 MVP, P7 complete]

## C1. `sandbox-runner` responsibilities

- Sole holder of Docker API access (ADR-005). It runs on the sandbox host and listens only on the internal network.
- Creates and destroys sandboxes, runs commands, manages long-running services, streams logs, attaches networks, registers ports, reaps expired resources.
- Never receives LLM credentials or platform secrets (ADR-013). Environment variables passed to execs are filtered through an allowlist.
- **Authentication:** every request carries `X-AIFP-Key-Id`, `X-AIFP-Timestamp` (Unix seconds, ±60 s skew), `X-AIFP-Nonce` and `X-AIFP-Signature`, as defined in 09 SC-18. Nonces are cached for 120 s against replay. Keys rotate with overlap (09).

## C2. Internal API (`/v1`, JSON; streams as NDJSON)

| Method & path | Purpose | Key request fields | Response |
|---|---|---|---|
| `POST /v1/sandboxes` | Create | `sandbox_id` (client-generated UUIDv7, idempotent), `org_id`, `project_id`, `run_id?`, `kind ∈ {task, gate, preview, analysis, import}`, `image`, `workspace_path`, `mount_mode ∈ {rw, ro}`, `extra_mounts[]` (ro baseline mirror), `limits{cpu, memory_mb, disk_gb, pids}`, `network ∈ {none, project}`, `labels{}`, `ttl_s` | `{sandbox_id, status, network_name}` |
| `GET /v1/sandboxes/{id}` | Inspect | — | `{status, created_at, expires_at, services[], resource_usage}` |
| `POST /v1/sandboxes/{id}/exec` | Run a command | `exec_id` (idempotent), `argv[]`, `cwd` (relative to `/workspace`), `env{}` (allowlisted keys), `timeout_s`, `egress_profile?` (C8), `stdin?` (≤ 64 KiB), `report_paths[]` | `{exec_id, status: running}` |
| `GET /v1/sandboxes/{id}/exec/{exec_id}` | Exec status | — | `{status ∈ running/exited/timed_out/killed/lost, exit_code, duration_ms, stdout_bytes, stderr_bytes, log_ref, reports[]}` |
| `GET /v1/sandboxes/{id}/exec/{exec_id}/stream` | Live output | `from_offset?` | NDJSON `{ts, stream: stdout|stderr, line}` … then `{event: "exit", exit_code}` |
| `POST /v1/sandboxes/{id}/exec/{exec_id}/kill` | Kill process group | `signal` (TERM, then KILL after 10 s) | `{status}` |
| `POST /v1/sandboxes/{id}/services` | Start a long-running service | `service_id`, `name`, `argv[]` or `image` (sidecar such as postgres), `cwd`, `env{}`, `port`, `readiness{http_path|tcp|command, timeout_s}`, `restart ∈ {never, on_failure}` | `{service_id, internal_host, internal_port, status}` |
| `GET /v1/sandboxes/{id}/services/{sid}` / `…/logs/stream` / `DELETE …` | Inspect / logs / stop | — | — |
| `POST /v1/sandboxes/{id}/services/{sid}/restart` | Restart a service | — | — |
| `POST /v1/sandboxes/{id}/tty` | Interactive terminal session [P7] | `cols`, `rows`, `argv` (default `bash -l`) | `{tty_id, ws_path}`; `api` relays the user WebSocket (13) |
| `GET/PUT /v1/workspaces/{project_id}/files`, `POST /v1/workspaces/{project_id}/git` | File and allowlisted git ops when `worker` does not share the workspace volume [v1.5 split topology] | path, content / git op | — |
| `DELETE /v1/sandboxes/{id}` | Destroy (idempotent) | `force` | `{status: destroyed}` |
| `GET /v1/health`, `GET /metrics` | Health, Prometheus | — | — |

Exec records are persisted by the **worker** in `sandbox_execs` (exec ID, sandbox ID, attempt/gate reference, argv, cwd, exit code, timings, `log_ref`, `timed_out`). Every `exec_ref` / `evidence_ref` in reports and gate results points to these rows.

## C3. Sandbox lifecycle (`sandbox_status`)

```mermaid
stateDiagram-v2
    [*] --> provisioning: POST /v1/sandboxes
    provisioning --> ready: container started, workspace mounted, health ok
    provisioning --> failed: image pull / start error
    ready --> running: exec or service active
    running --> ready: all execs exited, no services
    ready --> stopped: idle / ttl / explicit stop
    running --> stopped: ttl / cancel (processes killed)
    stopped --> ready: restart (preview)
    stopped --> destroyed: reaper / DELETE
    failed --> destroyed
    destroyed --> [*]
```

Kinds and default lifetimes: `task` (lives for the attempt; destroyed after merge or failure), `gate` (fresh per checkpoint/final; destroyed after the gate), `preview` (Part D), `analysis` (repository analysis; ≤ 1 h), `import` (Git clone/ZIP extract with egress; ≤ 20 min).

## C4. Images (`platform/sandbox-images/`)

| Image | Contents | Used by |
|---|---|---|
| `aifp/sbx-node22` | Node 22 LTS, npm/pnpm/yarn via corepack, git, `ai-factory` CLI (for `ai-factory commands --json`, 03 §11) | React, Next.js, Express, NestJS |
| `aifp/sbx-python312` | Python 3.12, `uv`, pip, git, build-essential (slim) | FastAPI, Flask, Django |
| `aifp/sbx-polyglot` | node22 + python312 | Full-stack MVP default (one sandbox for frontend + backend) |
| `aifp/sbx-php83` | PHP 8.3 CLI + common extensions, Composer, `ai-factory` CLI | Laravel/PHP source analysis and characterization runs [P6] |
| `aifp/sbx-dotnet8` | .NET 8 SDK | ASP.NET Core source analysis and characterization runs [P6] |
| `aifp/sbx-jdk21` | Temurin JDK 21, Maven/Gradle wrappers honoured | Spring Boot [P6] |
| `aifp/svc-postgres16`, `aifp/svc-mysql8`, `aifp/svc-redis7` | Service sidecars | DB services in the sandbox network |
| `aifp/sbx-playwright` | Playwright + Chromium | `browser.check`, `e2e_tests`, runtime console checks |

Implementation notes (P6 UI slice 2): `aifp/sbx-playwright` is Microsoft's Playwright Python image (`v1.49.1-noble`) with the matching Python package, as uid 10001 on a read-only root. Its first use is screenshots of an imported application's pages: `POST /v1/sandboxes/{id}/browse` runs it once as a companion container in the sandbox's own network namespace (`--network container:<sandbox>`), so it reaches the sandbox's service on `127.0.0.1` and nothing the sandbox could not, with the sandbox's workspace mount, no capabilities, 1 GiB, one CPU, and `--rm`. The script is the runner's (`spec.BROWSE_SCRIPT`): the worker names only the port, up to 30 pages (`{key, path}`, a path pattern) and a workspace folder; each page is opened in a 1280x800 viewport, captured whole once the network is idle, with its status, title and console errors in `results.json`. `GateRunner.run_source(pages=…)` takes them while the source runs for the golden-case recording, in the same session. Since P6 UI slice 3 the script also measures each page (`outline`: up to 80 elements, each with its box and computed colours, font, size, weight and corners). `browser.check` and `e2e_tests` are not built on it yet.

All images run as a non-root user (`aif`, uid 10001), are pinned by digest in `platform/sandbox-images/lock.json`, and are rebuilt weekly and vulnerability-scanned (12/09). **Container image builds of generated projects** (validating the DevOps agent's Dockerfile) run as a platform job in a dedicated rootless BuildKit sandbox [P9]. Agents never get a Docker socket.

## C5. Composition and networking

- Each project gets an internal bridge network `aifp-p-<project_short_id>` (`internal: true`, no route out). Sandboxes and service sidecars attach to it with DNS aliases: `db`, `backend`, `frontend`, `redis`, `mock-<name>` (e.g. `stripe-mock` for payment test flows in AS-01).
- `http.request`, `db.query` and `browser.check` tools may only target these aliases (04 §8.2).
- The preview gateway reaches preview services through a per-host `aifp-preview` network that attaches only the preview sandbox's exposed service (Part D).
- Projects never share networks, volumes or sandboxes. This supports AS-10 and TS-Q.

## C6. Resource limits and quotas

Defaults from 00 §3.5: **2 vCPU, 4 GiB RAM, 10 GiB disk, 512 PIDs** per sandbox, with service sidecars counted inside a project's allocation (e.g. postgres 0.5 vCPU / 512 MiB). The exact container hardening flags (capabilities, seccomp, read-only rootfs, no-new-privileges, user namespaces, gVisor runtime) are normative in **09 §Sandbox hardening**. This document does not restate them.

| Quota | Default |
|---|---|
| Concurrent sandboxes per org / per project | 6 / 3 |
| Concurrent execs per sandbox | 4 |
| Log retained live per exec | 5 MiB ring buffer; full log archived (gzip) up to 50 MiB, then truncated with a marker |
| Workspace size per project | 5 GiB (excluding dependency caches) |
| Dependency cache volumes | Shared per org and ecosystem, keyed by lockfile hash, read-only to other projects' sandboxes, LRU-evicted at 20 GiB per org |

## C7. Exec semantics

- `argv` is executed directly by the container runtime under `tini` as PID 1 in the sandbox. There is **no host shell**. Inside the sandbox, writer roles may invoke `bash -lc "<script>"` because the sandbox is the security boundary. The command policy (09) can still deny specific executables (`docker`, `sudo`, `mount`, …).
- `cwd` must resolve inside `/workspace`. `env` contains only adapter-declared keys plus non-secret project env (`.env.example` values). Secrets (generated-app secrets such as `JWT_SECRET`) are random per sandbox, never user-provided production secrets.
- Each exec gets its own process group. Timeout or kill signals the group.
- Output goes to (1) a ring buffer for `exec.run` tool results (head/tail truncation, 04 §8.4), (2) a streamed relay to the worker, which batches `log.lines` events, and (3) a full gzip archive in the object store (`log_ref`).
- Exit metadata (`exit_code`, `signal`, `timed_out`, `oom_killed`) is reported precisely. OOM leads to the gate status `error` (B3).

## C8. Egress

- Default network: `none` (project-internal only).
- Steps that need packages (`install`, `add_dependency`, `import`) request `egress_profile` (`npm`, `pypi`, `composer`, `nuget`, `maven`, `git-import`). The runner attaches the sandbox to the egress network **for that exec only** and routes through the allowlisting egress proxy (hosts per profile defined in 09; e.g. `registry.npmjs.org`, `pypi.org`, `files.pythonhosted.org`, `repo.packagist.org`, `api.nuget.org`, `repo.maven.apache.org`). It detaches afterwards.
- Anything outside the profile is denied by the proxy. A request for more needs a `network_egress` approval (A12).
- Repository clone (`import`) runs in an `import` sandbox through the `git-import` profile. URL validation and SSRF rules are in 09.

## C9. Runtime error detection

| Source | Detection | Event |
|---|---|---|
| Service process exit | Exit code / signal while expected running | `sandbox.service_exited` |
| Readiness / health probes | Probe failure after ready (every 15 s for previews) | `sandbox.runtime_error` |
| Log patterns | Adapter `error_patterns()` (Python `Traceback`, Node `UnhandledPromiseRejection` / `Error:` stacks, Vite/Next overlay errors, ASP.NET unhandled exception, PHP fatal) with 2 s debounce and excerpt capture | `sandbox.runtime_error` |
| Browser console | `browser.check` smoke on preview start and on demand: uncaught exceptions, failed requests (≥ 500), console errors | `preview.console_errors` |

During an active run, runtime errors on checkpoint/final sandboxes feed gate results. In a preview outside a run, they are shown to the user with a "Fix with AI" action that starts a `fix` run (P7).

## C10. Cleanup reaper (every 60 s, advisory-locked)

- Stop sandboxes past `expires_at` or idle beyond their kind's limit. Destroy stopped sandboxes after 10 min.
- Reconcile: containers or networks labelled `aifp.*` with no live `sandbox_environments` row are destroyed. Rows with no container are marked `destroyed`.
- Remove attempt worktrees of terminal tasks older than 7 days (branches pruned with them). Run `git gc --auto` per workspace weekly.
- Remove orphaned dependency cache entries (LRU), expired exports (24 h, 03 §9), and log segments past retention.

## C11. Admission control

`POST /v1/sandboxes` checks host capacity: Σ reserved CPU ≤ allocatable × 1.5 (CPU overcommit), Σ reserved memory ≤ allocatable × 1.0, free disk ≥ 20%. On refusal it returns `429 capacity_exhausted` with `retry_after_s`. The worker treats this as `sandbox_unavailable` (infra backoff, A8). The org and project quotas in C6 are checked by the worker before calling the runner.

---

## C12. Implementation status (P3 slice 5)

**Done:**
- **The interface.** `aifp/sandbox/client.py` defines the `SandboxClient` interface. `aifp/sandbox/service.py` (`SandboxService`) records `sandbox_environments` rows and a `sandbox_execs` row for every command.
- **`AIFP_SANDBOX_BACKEND`** selects the backend:
  - `none` (default): gates report `not_run`;
  - `local`: plain subprocesses in the attempt worktree. The settings refuse it outside `local` and `ci` environments, and the worker logs a warning;
  - `runner`: the hardened container runner described in this part. It needs `AIFP_SANDBOX_RUNNER_URL` and `AIFP_SANDBOX_RUNNER_KEY` (built in slice 27, below).
- **The local backend has no isolation.** It runs only fixed adapter commands:
  - `python` is the worker's interpreter;
  - environment variables come from an allowlist, so no worker secrets reach commands;
  - output is captured up to 1 MiB per stream, and timeouts kill the process;
  - installs are never run on it.

**Not yet:**
- the remaining runner features listed under slice 27 below;
- `exec.start_service` and `exec.stop_service`, and the runner's log streaming and gzip archive.

**Since P3 slice 27, the container runner (E3.7):**
- **The service** (`platform/sandbox-runner`): the §C2 API for sandboxes, execs and services, with signed requests (09 SC-18), over the Docker command line (argument arrays, no shell).
  - Create is idempotent on `sandbox_id`. Containers follow the 09 SC-28 template (`sandbox_runner/spec.py`); requests can lower the CPU, memory and PID limits, never raise them.
  - A command runs as its own session and process group under `timeout`, so a timeout or a kill ends everything it started. Output is kept up to 1 MiB per stream. `GET …/exec/{id}?wait_s=` waits for the end (an addition to §C2).
  - Services run detached in the same container. Health probes run `curl` inside the sandbox (`POST …/services/{sid}/probe`, an addition), so no port leaves it.
  - Env keys are allowlisted; paths must be relative, without `..`.
  - The host limit answers `429 capacity_exhausted` (§C11, by count). The reaper removes expired sandboxes and expired unknown `aifp.*` containers every 60 s.
  - **Shared engines and gone containers (P10 slice 23).**
    - **The reaper:** of the unknown containers, it removes only those that expired or stopped (`exited`, `dead`). A `created` container is still starting. A container labelled with another runner's `aifp.runner` id goes only once it has expired. Before this, a runner removed a container another runner had just created on the same engine.
    - **A gone container:** when `docker exec` or `docker network connect` answers that the container is gone ("No such container", "is not running"), the command is `lost` rather than an exit code, and the sandbox is destroyed. Its poll answers 404 "no such sandbox", so the worker's gates run the step again in a new sandbox after installing again.
    - **Late answers:** the worker's client asks a `POST` or `DELETE` again once when the runner's answer timed out (`ReadTimeout`). Each is idempotent on its id.
  - **Dependencies in memory (P10 slice 24).** Besides each Node project's `node_modules`, a PHP project's `vendor/` lives in the sandbox's memory (`dependency_dirs`, only where the sandbox installs). A Composer install of a Laravel app onto the Docker Desktop mount took 8 minutes, and one package's unzip ran past Composer's own 300 s. The runner lists the names it takes in `GET /v1/health` (`dependency_dirs`). The worker asks for `vendor` only from a runner that lists it, because an older runner refuses the name and so every PHP sandbox.
- **Images** (`platform/sandbox-images`): `python312` (with the FastAPI adapter's toolchain preinstalled) and `node22`, both as uid 10001.
- **The worker's client** (`aifp/sandbox/runner.py`): `AIFP_SANDBOX_BACKEND=runner` with `AIFP_SANDBOX_RUNNER_URL` and `AIFP_SANDBOX_RUNNER_KEY`. One sandbox per work directory, destroyed when the gate run or the attempt ends. It is the isolated backend, so agents get `exec.run` and `exec.logs` on it.
- **Unavailability:** an unreachable runner, a 429 or a 5xx makes a gate `error` (never `fail`) and an `exec.run` tool error.
- **Verification:** the runner's logic is tested without Docker over an in-memory engine. `tests/test_docker.py` checks the hardening on a real container (`docker inspect`), a read-only root, no network, the time limit and a service probe; it is skipped where Docker is unavailable. **It passes on Docker 29.6 (Docker Desktop, runc)** against the `aifp/sbx-python312` image; gVisor has not been tried.
- **Since P3 slice 28, egress (§C8):**
  - an exec may carry `egress_profile` (`npm`, `pypi`, `composer`, `nuget`, `maven`; `git-import` only in import sandboxes). For that exec the runner attaches the sandbox to the proxy's internal network (`AIFP_EGRESS_NETWORK`) and sets `HTTP(S)_PROXY`; a sandbox created with no network leaves `none` for the duration and returns to it. Callers cannot set the proxy variables themselves;
  - the proxy is Squid with the 12 §6 configuration (`platform/deploy/egress-proxy/`): HTTPS `CONNECT` to the SC-32 registries only, private destinations denied. All profiles share the registry port for now; a per-profile host split is not built;
  - the worker asks for egress only when `AIFP_SANDBOX_EGRESS=true`. The `install` gate then runs the adapter's install command with the adapter's profile (`pypi` for FastAPI); otherwise it stays `not_run`;
  - the `unit_tests` gate writes its JUnit report inside the workspace by a relative path and removes it afterwards, because a container shares only the workspace with the worker;
  - **verified against Docker:** `test_egress_reaches_only_allowed_registries` starts the real Squid image with this configuration on an internal network and checks that an exec with the `pypi` profile gets `200` from PyPI, that another host and plain HTTP are refused, and that the sandbox has no network before and after. The first run found two faults in `squid.conf` that kept the proxy from starting (a subdomain listed next to its parent domain, and an access log on `/dev/stdout`); both are fixed.
- **Since P4 slice 13, database sidecars (§C5):**
  - `POST /v1/sandboxes/{id}/databases {database_id, engine: "postgres"}` answers `{host: "db", port: 5432, name, url}`. The first request starts one PostgreSQL container for the sandbox; every request creates one empty database in it (`201`, or `200` for a repeated `database_id`). Requests that come in while the sidecar starts wait for `pg_isready` (up to `database_ready_s`, 180 s by default); the worker's client allows 180 s for this call. The sidecar belongs to its sandbox (one per sandbox and image, P7): the backend asks for it in the sandbox of the image whose commands use it.
  - The sidecar follows SC-28 as far as PostgreSQL allows: uid 70, read-only root, no capabilities, `no-new-privileges`, 0.5 CPU, 512 MiB, 128 PIDs, no published port. Its data is a tmpfs, so it is gone with the container. The password is random per sidecar and only returned to the caller.
  - **Network: one internal network per sandbox** (`aifp-s-<sandbox>`), not the project network of §C5: two sandboxes of a project must not see each other's `db`. A sandbox created with no network is moved from `none` to this network; it still has no route out. Egress for one exec is added on top as before.
  - Destroying the sandbox removes the sidecar and the network. Expired sidecars of an unknown sandbox are removed by the reaper; an orphaned network is not removed yet.
  - The worker's client: `SandboxClient.database(workdir)` (None on the local backend).
  - **Reading a database back (P6 slice 8):** `POST /v1/sandboxes/{id}/databases/{database_id}/snapshot {max_rows}` (1 to 10,000 rows per table, 1,000 by default) answers `{database_id, tables: [{table, columns, key, total, rows, truncated}]}` for the `public` schema, read with the sidecar's own `psql` (the sandbox images have no PostgreSQL client). It runs two statements, the catalog and then every table, under `PGOPTIONS` `default_transaction_read_only=on` and a 30 s statement timeout. Rows are ordered by primary key, or by the whole row without one. Every table and column name is quoted, because the application's migrations chose them. Output past the engine's 1 MiB is refused (`400`), not cut, and an unknown database is `404`. The worker's client: `SandboxClient.snapshot(workdir, url, image)`; the database id comes from the URL's `d_<hex>` name (None on the local backend).
  - **Who gets a database (slice 14).** The adapter turns the URL into its environment (`TechnologyAdapter.database_env`; `DATABASE_URL=postgresql+psycopg://…` for FastAPI):
    - `db_migration`, `unit_tests` and `backend_start` each get a new empty database. `backend_start` applies the migrations to it before starting the server; a failing migration fails the gate with the blocker `start-migrate`, and the server is not started;
    - an agent's `exec.run` commands share one database for the whole attempt, asked for on the first command after a stack is detected;
    - the gates record `metrics.database = "postgres"` when they had one.
  - **End to end (slice 15):** `backend/tests/integration/test_gates_on_runner.py` runs these gates through a live runner on a real engine and passes.
  - **Verified against Docker:** `test_database_sidecar_is_private_to_its_sandbox` checks the hardening with `docker inspect`, a query from the sandbox, a second empty database, a refused wrong password, no route out, and the clean-up. A manual run of the backend client against a live runner applied, reversed and re-applied an Alembic migration with PostgreSQL-only DDL.
- **Not yet:** other sidecars (MySQL, Redis, mocks) and the shared project network; log streaming and the gzip archive from the runner (the worker archives `exec.run` output); admission by CPU/memory/disk; adopting sandboxes after a runner restart; `exec.start_service`/`exec.stop_service` as agent tools; previews (Part D).

Since P3 slice 7, `exec.run` and `exec.logs` exist (04 §8.6). They are offered only on isolated sandboxes, so agents never get them on the local backend.

# Part D — Live preview [P4 basic, P7 complete]

## D1. Concepts

A `preview_session` belongs to one project and one preview sandbox. It has a route table, a token hash, `created_by`, `expires_at`, `last_activity_at` and a status:

`preview_status ∈ {starting, ready, error, stopped, expired}`

v1 limits: one active preview per project, three per organization.

## D2. Lifecycle

```
POST preview/start (13) → job preview_start
  ├─ choose commit: latest checkpoint (default) | run-branch head | main
  ├─ create/reuse preview sandbox (kind=preview, image per adapters, ttl 4 h)
  ├─ install (skipped when the dependency-cache key = lockfile sha matches)
  ├─ start services in adapter order: db → migrate_cmd → seed (dev seed) → backend dev_cmd → frontend dev_cmd
  ├─ wait for readiness probes (90 s each)
  ├─ register route table + issue preview token
  └─ status=ready, event preview.ready {preview_id, url}
stop: user / idle 30 min / max 4 h / project deleted → services stopped, sandbox destroyed, status=stopped|expired
restart: per service or all (keeps the sandbox; re-runs readiness)
```

`last_activity_at` is reported by the gateway every 60 s for sessions with traffic. The reaper expires sessions idle for 30 minutes.

**A restart the runner cannot serve (P10 slice 25).** When the runner does not answer in time (`SandboxUnavailableError`, a loaded host), a restart ends the preview in `error` with "The sandbox is not available", as a start does, and the job succeeds. Before, it ended as "an unexpected error" and failed the job. A sandbox the runner no longer knows is still started again in a new sandbox.

## D3. Routing (`preview-gateway`, ADR-006)

- Primary URL: `https://{preview_id}.{PREVIEW_DOMAIN}` (dev: `http://{preview_id}.preview.localhost:8200`). `preview_id` is 26 characters of random base32 (≥ 128 bits), unguessable and unrelated to project IDs.
- Optional per-service host: `https://{preview_id}--{service}.{PREVIEW_DOMAIN}`, e.g. `--api` for direct OpenAPI docs.
- Resolution: the gateway never talks to `api` or the control network. It calls `sandbox-runner` `GET /internal/routes/{preview_id}` over the `sandbox_internal` network (HMAC-authenticated; `AIFP_SANDBOX_RUNNER_ROUTES_URL`, see 12) and caches `{routes[], token_hash, expires_at, status}` for 30 s. `worker` registers routes on the runner when it starts preview services and deregisters them on stop/expiry/revoke. Deregistration also busts the gateway cache. Activity (`last_activity_at`) flows gateway → runner → `api` through the runner's existing `POST /internal/v1/sandbox-events` callback.
- Route table: ordered `(path_prefix → upstream host:port)`. The default is a single upstream (the frontend dev server, which proxies `/api` to `backend` inside the project network, configured by the adapter). An explicit `/api` route to `backend:8000` is used for production-build previews.
- WebSocket upgrade is supported for HMR. Adapters configure dev servers for proxied hosts (Vite `server.hmr.clientPort = 443` and `allowedHosts`; Next.js `allowedDevOrigins`).
- The gateway injects no identity or request headers into apps. It adds only the two security response headers defined in 09 SC-36, and it strips the `aifp_pv` cookie before proxying upstream.

## D4. Preview tokens

- Token format, claims and keys are normative in **09 SC-35**: a single-use compact JWS signed with **EdDSA (Ed25519)** by `api` (`AIFP_PREVIEW_SIGNING_KEY`), with `aud="preview"`, `pid`, `prj`, `org`, `sub`, `iat`, `exp` (≤ 15 min, `AIFP_PREVIEW_TOKEN_TTL_S`) and `jti`. The gateway holds only public keys (`AIFP_PREVIEW_VERIFY_KEYS`). It is issued via the preview URL endpoint (13) only to users with `project:view_preview` (09).
- First request: the iframe loads `https://{pid}.{PREVIEW_DOMAIN}/__aifp/auth?t=<token>`. The gateway verifies the token, then sets cookie `aifp_pv` scoped to exactly that host: `Secure; HttpOnly; SameSite=None; Partitioned; Path=/`. CHIPS partitioning keeps the iframe working when third-party cookies are blocked. It then redirects to `/` so the token leaves the URL. Cookie values are opaque IDs bound to the preview's `token_hash`. Rotating the hash (on restart or revoke) invalidates them. Response-header policy (two security headers only, `Set-Cookie` rewriting) is in 09 SC-36.
- **Open in new tab** uses the same token flow as a first-party context.
- Because `PREVIEW_DOMAIN` is a separate registrable domain (ADR-006), generated apps can never read platform session cookies.

## D5. Workspace UI integration

- An iframe with `sandbox="allow-scripts allow-forms allow-same-origin allow-popups allow-downloads allow-modals"`. `allow-same-origin` is safe because the origin is the isolated preview domain.
- Device frames: **Desktop** 1440×900, **Tablet** 768×1024, **Mobile** 390×844. Toolbar: refresh, fullscreen, open in new tab, restart (service menu), status badge (`starting`/`ready`/`error`), commit indicator.
- The logs panel subscribes to `log.lines` events filtered by preview service. The runtime error list comes from `sandbox.runtime_error` and `preview.console_errors`.
- No script is injected into generated apps in v1. Console capture uses the headless `browser.check` smoke (C9). An opt-in dev overlay is `Later`.

## D6. Limits

Gateway per-preview rate limit: 50 req/s burst 200. Max request body: 25 MiB. Idle WebSocket timeout: 10 min. Only GET/HEAD are allowed when `status ≠ ready` (it serves a starting/error page).

---

# Part E — Technology adapters [P3 framework, P4 build adapters, P6 source analysers]

## E1. Protocol

```python
from typing import Protocol, Literal, Sequence
from dataclasses import dataclass, field

@dataclass(frozen=True)
class CommandSpec:
    argv: tuple[str, ...]
    cwd: str = "."                              # relative to /workspace
    env: dict[str, str] = field(default_factory=dict)
    timeout_s: int = 900
    egress_profile: str | None = None           # C8
    report_paths: tuple[str, ...] = ()          # artifacts to collect
    report_format: Literal["junit", "vitest_json", "jest_json", "trx", "pytest_json", "none"] = "none"

@dataclass(frozen=True)
class ProbeSpec:
    kind: Literal["http", "tcp", "command"]
    target: str                                 # "/health" | "8000" | argv string
    expect_status: int = 200
    timeout_s: int = 90

@dataclass(frozen=True)
class ServiceSpec:
    name: str                                   # "backend" | "frontend"
    command: CommandSpec
    port: int
    readiness: ProbeSpec
    depends_on: tuple[str, ...] = ()

@dataclass(frozen=True)
class EnvVarSpec:
    name: str; description: str; example: str; secret: bool; required: bool

@dataclass(frozen=True)
class DetectionResult:
    adapter_key: str
    root: str                                   # sub-directory for monorepos
    confidence: float                           # 0..1
    evidence: tuple[str, ...]                   # files/keys that matched
    profile: "StackProfile"

@dataclass(frozen=True)
class StackProfile:                             # aif-build-automation "PROJECT_PROFILE" equivalent
    adapter_key: str; root: str; language: str; language_version: str | None
    package_manager: str | None; frameworks: tuple[str, ...]; test_frameworks: tuple[str, ...]
    linters: tuple[str, ...]; migrations_tool: str | None; has_docker: bool; ci: tuple[str, ...]
    warnings: tuple[str, ...] = ()

class TechnologyAdapter(Protocol):
    key: str                                    # "react-vite-ts", "fastapi", ...
    kind: Literal["frontend", "backend", "fullstack", "database"]
    capabilities: frozenset[str]                # {"build","test","dev","migrate","e2e","source_analysis","target_generation"}

    def detect(self, tree: "RepoSnapshot") -> Sequence[DetectionResult]: ...
    def init_project(self, spec: "ScaffoldSpec") -> "ScaffoldPlan": ...       # files + commands; deterministic templates
    def sandbox_image(self, profile: StackProfile) -> str: ...                 # pinned image ref
    def install_cmd(self, profile: StackProfile) -> CommandSpec: ...
    def compile_cmd(self, profile: StackProfile) -> CommandSpec | None: ...
    def build_cmd(self, profile: StackProfile) -> CommandSpec | None: ...
    def test_cmd(self, profile: StackProfile, scope: Literal["unit","api","integration","e2e","all"]) -> CommandSpec | None: ...
    def dev_cmd(self, profile: StackProfile) -> ServiceSpec: ...
    def dev_port(self, profile: StackProfile) -> int: ...
    def migrate_cmd(self, profile: StackProfile) -> CommandSpec | None: ...
    def lint_cmd(self, profile: StackProfile) -> CommandSpec | None: ...
    def env_template(self, profile: StackProfile) -> Sequence[EnvVarSpec]: ...
    def parse_test_report(self, data: bytes, fmt: str) -> "TestReport": ...
    def runtime_probe(self, profile: StackProfile) -> ProbeSpec: ...
    def shared_files(self, profile: StackProfile) -> Sequence[str]: ...        # integrator-owned (04 §10.3 V5)
    def generated_files(self, profile: StackProfile) -> Sequence[str]: ...     # lockfiles etc. (A15.3)
    def add_dependency(self, profile: StackProfile, dep: "DependencySpec") -> CommandSpec: ...
    def egress_profile(self) -> str: ...
    def error_patterns(self) -> Sequence["re.Pattern[str]"]: ...
    def migration_analyser(self, profile: StackProfile) -> "MigrationAnalyser | None": ...  # destructive-change detection (A12)
    def migration_capabilities(self) -> "MigrationCapabilities": ...                       # source/target support (15)
```

Adapters are registered via the Python entry-point group `aifp.stacks`. They are pure and deterministic: they return specs and plans and never execute anything themselves.

## E2. Detection order

This follows the CLI's `aif-build-automation` §2 pipeline, applied per candidate root (repo root, then `apps/*`, `packages/*`, `frontend/`, `backend/`, `server/`, `client/`, and directories with their own manifest):

1. **Primary language** (file-extension histogram over tracked files, excluding vendored/generated paths)
2. **Package manager and build entrypoints** (`package.json` + lockfile type; `pyproject.toml`/`requirements*.txt`/`uv.lock`; `composer.json`; `*.csproj`/`*.sln`; `pom.xml`/`build.gradle(.kts)` + wrappers). If both Maven and Gradle are present → prefer Gradle and add a warning to `profile.warnings` (the CLI rule).
3. **Frameworks** from manifests (react, vite, next, express, @nestjs/core, fastapi, django, flask, laravel/framework, Microsoft.AspNetCore.*, spring-boot-starter-*)
4. **Docker** (Dockerfile, compose services, exposed ports)
5. **CI** (.github/workflows, .gitlab-ci.yml)
6. **Database and migrations** (alembic.ini, prisma/schema.prisma, `database/migrations`, EF `Migrations/`, Flyway/Liquibase)
7. **Tests** (pytest/vitest/jest/phpunit/xunit/junit config)
8. **Linters and formatters**
9. **Monorepo** layout (workspaces, nx/turbo)
10. → `StackProfile` per root. The highest-confidence adapter per root wins. Ties are listed in the repository analysis report (14/15) for the user to confirm.

For Node and Composer projects, detection also runs `ai-factory commands --json` inside the analysis sandbox to obtain the declared script catalogue (03 §11). Discovered commands are **declared, not trusted**: nothing is executed because it was discovered.

## E3. v1 adapters and commands

| Adapter (`key`) | Image | install | compile | build | test (report) | dev (port) | migrate | Probe |
|---|---|---|---|---|---|---|---|---|
| `react-vite-ts` [P4] | sbx-node22 / polyglot | `npm ci` (`pnpm i --frozen-lockfile` / `yarn --immutable` by lockfile) | `npx tsc --noEmit -p .` | `npm run build` | `npx vitest run --reporter=junit --outputFile=reports/vitest.xml` (junit); e2e: `npx playwright test --reporter=junit` | `npm run dev -- --host 0.0.0.0 --port 5173` (5173) | — | HTTP `/` 200 |
| `nextjs` [P4] | sbx-node22 | as above | `npx tsc --noEmit` | `npx next build` | vitest or jest with a junit reporter | `npx next dev -H 0.0.0.0 -p 3000` (3000) | — | HTTP `/` 200 |
| `fastapi` [P3/P4] | sbx-python312 / polyglot | `uv sync --frozen` (fallback `pip install -r requirements.txt`) | `python -m compileall -q app` (+ `mypy app` if configured) | — (prod start in `runtime`: `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2`) | `pytest -q --junitxml=reports/pytest.xml` (junit) | `uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload` (8000) | `alembic upgrade head` (down-check `alembic downgrade -1 && alembic upgrade head`) | HTTP `/health` 200 (scaffold guarantees it) |
| `express` [P4] | sbx-node22 | `npm ci` | `npx tsc --noEmit` (if TS) | `npm run build` (if defined) | `npx vitest run --reporter=junit …` or `npx jest --ci --reporters=default --reporters=jest-junit` | `npm run dev` (`PORT=3000`) | `npx prisma migrate deploy` / `npx knex migrate:latest` (by detection) | HTTP `/health` 200 |
| `nestjs` [P4] | sbx-node22 | `npm ci` | `npx tsc --noEmit -p tsconfig.json` | `npm run build` | `npx jest --ci --reporters=default --reporters=jest-junit` | `npm run start:dev` (3000) | TypeORM `npm run migration:run` / Prisma | HTTP `/health` 200 |
| `postgres` (db) [P3] | svc-postgres16 | — | — | — | — | sidecar `db:5432` | — | `pg_isready` |
| `sqlite` (db) [P4] | — (file) | — | — | — | — | — | — | file exists |
| `laravel` (source analyser; run where bootable) [P6] | sbx-php83 + svc-mysql8 | `composer install --no-interaction` | `php -l` (changed files) | — | `php artisan test --log-junit reports/phpunit.xml` / `vendor/bin/phpunit --log-junit …` | `php artisan serve --host=0.0.0.0 --port=8000` | `php artisan migrate --force` | HTTP `/` < 500 |
| `aspnetcore` (source analyser; run) [P6] | sbx-dotnet8 | `dotnet restore` | `dotnet build --no-restore` | `dotnet publish -c Release` | `dotnet test --logger "trx;LogFileName=reports/test.trx"` (trx → junit) | `dotnet run --urls http://0.0.0.0:8080` (8080) | `dotnet ef database update` (if EF tools present) | HTTP `/health` or `/` < 500 |
| `flask` (source analyser; run) [P5 slice 11] | sbx-python312 + PostgreSQL sidecar | `python -m pip install -r requirements.txt` | `python -m compileall -q` (environments left out) | — | `python -m pytest --junitxml=…` | `python -m flask run --host 127.0.0.1 --port <p> --no-reload` (the app as `flask` finds it: `FLASK_APP`, else `wsgi.py`/`app.py`) | `python -m flask db upgrade` (Flask-Migrate; `DATABASE_URL` and `SQLALCHEMY_DATABASE_URI` as `postgresql+psycopg://`) | HTTP `/health` 200 |
| `spring-boot` (source analyser; run) [P5 slice 12] | sbx-jdk21 + PostgreSQL sidecar | `mvn -B -q -DskipTests package` (through the proxy: the image's `mvn` writes Maven's proxy settings from `HTTPS_PROXY`) | `mvn -o compile` | — (packaged at install) | `mvn -o test` (Surefire JUnit) | `java -jar target/*.jar --server.port <p> --server.address 127.0.0.1` | at startup (Flyway/Liquibase; `SPRING_DATASOURCE_URL`/`USERNAME`/`PASSWORD`) | HTTP `/`, any answer < 500 |

Egress profiles: node adapters → `npm`; python → `pypi`; laravel → `composer`; aspnetcore → `nuget`; spring-boot → `maven`.

Implementation notes (P7 slice 1): the `laravel` adapter runs in `sbx-php83` with the PostgreSQL sidecar (`DB_CONNECTION=pgsql`, `DB_URL`); MySQL sidecars are not built. Compile is `php -l` over every PHP file of `app`, `bootstrap`, `config`, `database`, `routes` and `tests`. Tests are `php vendor/bin/phpunit --do-not-cache-result --log-junit …` (feature tests run in-process, so there is no API suite). The server is PHP's own on `public/` (`php -S 127.0.0.1:<port> -t public`: `artisan serve` filters the environment), and the probe is Laravel 11's `/up` with 200. Every command gets a throwaway `APP_KEY`.

Implementation notes (P7 slice 2): the `aspnetcore` adapter runs in `sbx-dotnet8` (the .NET 8 SDK and `dotnet ef`). Install is `dotnet restore`, compile `dotnet build` of the solution (or the project), tests `dotnet test` with a TRX report per test project (read by `read_report`, which also reads JUnit), migrations `dotnet ef database update` (down one: the previous migration, or `0`), dev `dotnet run` in Development, production a Release build then `dotnet run --no-build` in Production; the probe is `/health`. A fixed script in the sandbox chooses the solution or project, since the SDK refuses to guess when a solution sits beside the project. The database is a SQLite file named in the connection string the code reads (`CONNECTIONSTRINGS__<NAME>`, `Migration.sqlite_url`): EF Core's provider is chosen in code, so the adapter declares `database_service = False` and no PostgreSQL sidecar is started for it. Only a web project at the repository root runs yet.

Implementation notes (P5 slices 10 and 11, sources that run): a migration's source runs in its adapter's sandbox for the route listing, the recorded golden cases and the screenshots (15 §5.2, §5.8). An adapter lists routes with an optional `introspect_cmd(output)` writing the listing format the coverage check reads (`introspection.listed_routes`: `[{method, uri, name, action}]`, Laravel's `route:list --json`). `express`: `aifp/adapters/express_routes.cjs`, passed to `node -e` so nothing is written into the project, records every `express()` application while the entry module loads (`listen` binds nothing) and walks Express 4's router stack. `flask` (new, before `fastapi` in detection, since `flask` must be a requirement and `fastapi` must not): a script passed to `python -c` loads the application as the `flask` command does and lists `app.url_map` (without `static`, `HEAD` and `OPTIONS`). Both scripts stay under the sandbox-runner's 8,192-character argument limit. A source declares no production WSGI server the platform could rely on, so `flask run` without the reloader and debugger starts it for recording. `spring-boot` (P5 slice 12, before `flask` in detection: a `pom.xml` with `spring-boot-starter-web`; Gradle builds are not run yet, as the wrapper downloads from a host the allowlist leaves out): the `jdk21` image (`sandbox-images/jdk21`, Maven 3.9 and Temurin 21, non-root, read-only root, Maven's repository in the `/tmp` tmpfs) packages the application during `install`, when the network is there. A Spring application cannot start without its database, so it declares `introspect_with_database` and the runner lists its routes after migrating: the listing starts the jar once with `RequestMappingHandlerMapping` logging at TRACE, waits for `Started`, stops it and hands back the log, whose mappings `introspection.listed_routes` reads (`/error` left out). Its probe path `/` usually sits behind sign-in, so it declares `health_any_answer`: any answer below 500 is up. The sandbox-runner now passes `SPRING_DATASOURCE_URL`/`USERNAME`/`PASSWORD`, `FLASK_DEBUG` and `SQLALCHEMY_DATABASE_URI` (the last two were dropped before, harmlessly for flask-mini).

Shared files (integrator-owned) per adapter, for example: `react-vite-ts` → `package.json`, lockfiles, `vite.config.ts`, `src/main.tsx`, `src/App.tsx` (route registry), `tsconfig*.json`; `fastapi` → `pyproject.toml`, `uv.lock`/`requirements*.txt`, `app/main.py` (router registry), `alembic/env.py`, `app/core/config.py`. Plus, for every project: `docker-compose*.yml`, `.env.example`, root `README.md` (owned by documentation after the scaffold).

## E4. Database adapters in the sandbox

- DB services run as sidecars on the project network (alias `db`) with ephemeral volumes for `task`/`gate` sandboxes. Preview sandboxes get a persistent per-preview volume, destroyed with the preview.
- Connection details are injected as `DATABASE_URL` (random credentials per sandbox).
- Baseline data (Mode B/C): when the imported repository includes seed/fixture data or a user-uploaded dump, the `db_migration` and `regression_tests` gates restore it into the sidecar first (`pg_restore` / `mysql < dump`), so destructive-change detection and regression comparisons run against realistic data.
- SQLite projects use a file under `/workspace/.aifp-data/`, which is excluded from export.

## E4a. Implementation status (P3 slice 5)

**Done:** `aifp/adapters/fastapi.py`, the FastAPI adapter v0.
- **Detection:** `app/main.py` exists, or `pyproject.toml`/`requirements.txt` mention fastapi.
- **Commands:**
  - install: `pip install -r requirements.txt`, in isolated sandboxes only;
  - compile: `python -m compileall -q app`;
  - tests: `pytest` with a JUnit report;
  - dev server: `uvicorn app.main:app` on 127.0.0.1, probed at `/health`.

`aifp/adapters/base.py` holds the protocol and the JUnit parser, which is size-capped and gives per-test outcomes. Other adapters arrive in P4.

## E5. Adding an adapter

1. Implement `TechnologyAdapter` in `aifp/stacks/<key>/` and register it under the `aifp.stacks` entry point.
2. Add or extend a sandbox image (pin its digest) and an egress profile (09 review required).
3. Add a fixture repository `platform/fixtures/stacks/<key>-mini/` with at least one passing test and a health endpoint.
4. Pass the parametric contract suite `tests/stacks/test_adapter_contract.py`: detection on the fixture, scaffold produces a project whose `install → compile → test → dev probe` all pass in a real sandbox, report parsing round-trips, `shared_files()` and `generated_files()` cover the manifests.
5. Add `platform/playbooks/stacks/<key>.md` (and `<key>.testing.md`) for agents. Bump the affected agent definition versions (04 §5.1).
6. Update the supported-stack matrix in [02](02_PRODUCT_REQUIREMENTS.md) and this table.

---
**Related:** [03 Architecture](03_SYSTEM_ARCHITECTURE.md) · [04 Agents](04_AGENT_ARCHITECTURE.md) · [05 Database](05_DATABASE_DESIGN.md) · [07 Token Optimization](07_TOKEN_OPTIMIZATION.md) · [09 Security](09_SECURITY_ARCHITECTURE.md) · [11 Testing](11_TESTING_STRATEGY.md) · [12 Deployment](12_DEPLOYMENT_ARCHITECTURE.md) · [13 API](13_API_SPECIFICATION.md) · [15 Migration](15_MIGRATION_ENGINE.md)
