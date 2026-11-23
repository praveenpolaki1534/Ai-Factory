/**
 * Apply SSE envelopes (13 §3.3) to execution state (pure).
 *
 * Payloads are read defensively: the orchestrator already emits some events with slightly
 * different fields than the catalogue (for example `task.created` per task with `key`, not a
 * batched `tasks[]`). When an event mentions something the client has not loaded (a new run, a task
 * without a title) the state is marked `needsRefetch` and the feed reloads the REST snapshot.
 */
import type { EventEnvelope, Run, RunStatus, Task, TaskStatus } from "@/api/contract";
import { deriveAgents, pathFromToolSummary } from "@/features/execution/derive";
import {
  type ActivityItem,
  type ExecutionInfo,
  type ExecutionState,
  type FileTouch,
  LIMITS,
  NO_REVISIONS,
  type Revisions,
  type LogEntry,
  type TimelineEntry,
  type Tone,
  type Usage,
  ZERO_USAGE,
} from "@/features/execution/model";
import { humanize, roleInfo } from "@/features/execution/roles";
import { formatDuration } from "@/lib/format";

export function emptyState(projectId: string): ExecutionState {
  return {
    projectId,
    run: null,
    tasks: {},
    taskChangedAt: {},
    executions: {},
    executionByTask: {},
    executionByRole: {},
    roleUsage: {},
    files: [],
    timeline: [],
    activity: {},
    logs: [],
    gates: {},
    tests: {},
    previews: {},
    approvals: {},
    budget: null,
    agents: {},
    lastEventId: null,
    needsRefetch: false,
    revisions: NO_REVISIONS,
  };
}

export interface Snapshot {
  run: Run | null;
  tasks: Task[];
}

// How far a task has moved through its lifecycle. A REST snapshot that was in flight while an event
// arrived may be older than that event; the further-along status wins (08 §A3 moves forward).
const PROGRESS: Record<string, number> = {
  pending: 0,
  ready: 1,
  running: 2,
  waiting: 2,
  retrying: 2,
  completed: 3,
  failed: 3,
  blocked: 3,
  cancelled: 3,
  skipped: 3,
};

function mergeTask(live: Task | undefined, fetched: Task): Task {
  if (!live) return fetched;
  if ((PROGRESS[live.status] ?? 0) > (PROGRESS[fetched.status] ?? 0)) {
    return {
      ...fetched,
      status: live.status,
      started_at: fetched.started_at ?? live.started_at,
      completed_at: live.completed_at,
      attempt_count: Math.max(live.attempt_count, fetched.attempt_count),
    };
  }
  return fetched;
}

/** Replace run and tasks with a REST snapshot; keep the live event history. */
export function hydrate(state: ExecutionState, snapshot: Snapshot): ExecutionState {
  const sameRun = state.run?.id === snapshot.run?.id;
  const tasks: Record<string, Task> = {};
  for (const task of snapshot.tasks)
    tasks[task.id] = sameRun ? mergeTask(state.tasks[task.id], task) : task;
  const next: ExecutionState = {
    ...state,
    run: snapshot.run,
    tasks,
    needsRefetch: false,
    ...(sameRun
      ? {}
      : { executions: {}, executionByTask: {}, executionByRole: {}, gates: {}, files: [] }),
    // Switching from one loaded run to another (run selector): its history starts fresh. The very
    // first hydrate keeps events that arrived before it.
    ...(!sameRun && state.run !== null
      ? { timeline: [], activity: {}, logs: [], tests: {}, previews: {}, taskChangedAt: {} }
      : {}),
  };
  return { ...next, agents: deriveAgents(next) };
}

export function setRoleUsage(state: ExecutionState, usage: Record<string, Usage>): ExecutionState {
  return { ...state, roleUsage: usage };
}

// ---------------------------------------------------------------- field readers

type Data = Record<string, unknown>;

function str(data: Data, key: string): string | null {
  const value = data[key];
  return typeof value === "string" ? value : null;
}

function num(data: Data, key: string): number | null {
  const value = data[key];
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value))) {
    return Number(value);
  }
  return null;
}

function bool(data: Data, key: string): boolean | null {
  const value = data[key];
  return typeof value === "boolean" ? value : null;
}

function strings(data: Data, key: string): string[] {
  const value = data[key];
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

function isData(value: unknown): value is Data {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function records(data: Data, key: string): Data[] {
  const value = data[key];
  return Array.isArray(value) ? value.filter(isData) : [];
}

function cap<T>(list: T[], limit: number): T[] {
  return list.length > limit ? list.slice(list.length - limit) : list;
}

// ---------------------------------------------------------------- task helpers

const TERMINAL_TASK: ReadonlySet<string> = new Set([
  "completed",
  "failed",
  "blocked",
  "cancelled",
  "skipped",
]);

function stubTask(id: string, runId: string, data: Data): Task {
  return {
    id,
    run_id: runId,
    key: str(data, "key") ?? str(data, "task_key") ?? id.slice(0, 8),
    role: str(data, "role") ?? "orchestrator",
    task_type: str(data, "task_type") ?? "",
    title: str(data, "title") ?? str(data, "key") ?? str(data, "task_key") ?? "Task",
    status: (str(data, "status") as TaskStatus | null) ?? "pending",
    wait_reason: null,
    blocked_reason: null,
    priority: 50,
    critical_path: 0,
    owned_paths: [],
    gates: [],
    requirement_keys: [],
    is_mandatory: true,
    attempt_count: 0,
    max_attempts: 3,
    retry_at: null,
    inserted_cause: str(data, "cause") ?? "plan",
    started_at: null,
    completed_at: null,
  };
}

function taskLabel(task: Task | undefined): string {
  return task ? task.title : "a task";
}

function taskStatusEntry(
  task: Task | undefined,
  to: string,
  reason: string | null,
): { text: string; tone: Tone } {
  const name = task ? roleInfo(task.role).name : "Agent";
  const title = taskLabel(task);
  switch (to) {
    case "ready":
      return { text: `${title} is ready to start`, tone: "idle" };
    case "running":
      return { text: `${name} started ${title}`, tone: "busy" };
    case "waiting":
      return {
        text: `${name} is waiting on ${title}${reason ? ` (${humanize(reason)})` : ""}`,
        tone: "warn",
      };
    case "retrying":
      return { text: `${title} failed an attempt; ${name} will retry`, tone: "warn" };
    case "completed":
      return { text: `${name} completed ${title}`, tone: "ok" };
    case "failed":
      return { text: `${title} failed${reason ? `: ${reason}` : ""}`, tone: "fail" };
    case "blocked":
      return { text: `${title} is blocked${reason ? `: ${reason}` : ""}`, tone: "fail" };
    case "skipped":
      return { text: `${title} was skipped`, tone: "idle" };
    case "cancelled":
      return { text: `${title} was cancelled`, tone: "idle" };
    default:
      return { text: `${title}: ${humanize(to)}`, tone: "idle" };
  }
}

function runStatusEntry(runNo: number | null, to: string): { text: string; tone: Tone } {
  const name = runNo === null ? "Run" : `Run #${String(runNo)}`;
  switch (to as RunStatus) {
    case "running":
      return { text: `${name} is running`, tone: "busy" };
    case "paused":
      return { text: `${name} paused`, tone: "warn" };
    case "waiting_approval":
      return { text: `${name} is waiting for approval`, tone: "warn" };
    case "budget_exhausted":
      return { text: `${name} stopped: budget exhausted`, tone: "fail" };
    case "completed":
      return { text: `${name} completed`, tone: "ok" };
    case "failed":
      return { text: `${name} failed`, tone: "fail" };
    case "cancelled":
      return { text: `${name} was cancelled`, tone: "idle" };
    case "queued":
      return { text: `${name} is queued`, tone: "idle" };
    default:
      return { text: `${name}: ${humanize(to)}`, tone: "idle" };
  }
}

const PHASE_TEXT: Record<string, string> = {
  analyzing: "Project analysis started",
  planning: "Planning started",
  architecture_ready: "Architecture and database design completed",
  developing: "Implementation started",
  integrating: "Integration checkpoint running",
  testing: "Tests executing",
  debugging: "Debugging started",
  reviewing: "Code and security review started",
};

// ---------------------------------------------------------------- reducer

interface Draft {
  state: ExecutionState;
  roles: Set<string>;
  timeline: TimelineEntry[];
  activity: Map<string, ActivityItem[]>;
}

function addTimeline(
  draft: Draft,
  env: EventEnvelope,
  text: string,
  tone: Tone,
  role: string | null,
) {
  const task = env.task_id ? draft.state.tasks[env.task_id] : undefined;
  draft.timeline.push({
    id: env.id,
    ts: env.ts,
    type: env.type,
    role: role ?? task?.role ?? null,
    taskId: env.task_id,
    taskKey: task?.key ?? null,
    text,
    tone,
  });
}

function addActivity(draft: Draft, role: string, item: ActivityItem) {
  const list = draft.activity.get(role);
  if (list) list.push(item);
  else draft.activity.set(role, [item]);
}

function bump(draft: Draft, area: keyof Revisions) {
  const revisions = draft.state.revisions;
  draft.state = { ...draft.state, revisions: { ...revisions, [area]: revisions[area] + 1 } };
}

function updateTask(draft: Draft, id: string, patch: Partial<Task>) {
  const current = draft.state.tasks[id];
  if (!current) return;
  draft.state = { ...draft.state, tasks: { ...draft.state.tasks, [id]: { ...current, ...patch } } };
  draft.roles.add(current.role);
}

function updateExecution(draft: Draft, id: string, patch: (exec: ExecutionInfo) => ExecutionInfo) {
  const current = draft.state.executions[id];
  if (!current) return;
  draft.state = { ...draft.state, executions: { ...draft.state.executions, [id]: patch(current) } };
  draft.roles.add(current.role);
}

function ensureExecution(draft: Draft, env: EventEnvelope, data: Data): ExecutionInfo | null {
  const id = str(data, "agent_execution_id");
  if (!id) return null;
  const existing = draft.state.executions[id];
  if (existing) return existing;
  const task = env.task_id ? draft.state.tasks[env.task_id] : undefined;
  const exec: ExecutionInfo = {
    id,
    taskId: env.task_id,
    role: str(data, "role") ?? task?.role ?? "orchestrator",
    attempt: num(data, "attempt_no"),
    model: str(data, "model"),
    provider: str(data, "provider"),
    tier: str(data, "tier"),
    effort: str(data, "effort"),
    escalated: bool(data, "escalated") ?? false,
    status: "running",
    startedAt: env.ts,
    completedAt: null,
    turns: 0,
    toolTurns: 0,
    lastTool: null,
    lastMessage: null,
    usage: ZERO_USAGE,
    errorCode: null,
  };
  draft.state = {
    ...draft.state,
    executions: { ...draft.state.executions, [id]: exec },
    executionByRole: { ...draft.state.executionByRole, [exec.role]: id },
    ...(env.task_id
      ? { executionByTask: { ...draft.state.executionByTask, [env.task_id]: id } }
      : {}),
  };
  draft.roles.add(exec.role);
  return exec;
}

function addFiles(draft: Draft, touches: FileTouch[]) {
  if (touches.length === 0) return;
  // Newest first, one entry per path.
  const paths = new Set(touches.map((t) => t.path));
  const rest = draft.state.files.filter((f) => !paths.has(f.path));
  draft.state = {
    ...draft.state,
    files: [...touches.reverse(), ...rest].slice(0, LIMITS.files),
  };
  for (const t of touches) if (t.role) draft.roles.add(t.role);
}

function isOtherRun(state: ExecutionState, env: EventEnvelope): boolean {
  return env.run_id !== null && state.run !== null && env.run_id !== state.run.id;
}

function applyOne(draft: Draft, env: EventEnvelope) {
  const data = env.data;
  const { state } = draft;

  if (env.type.startsWith("run.")) {
    const runNo = num(data, "run_no");
    if (env.type === "run.created" || state.run === null || isOtherRun(state, env)) {
      // A run the client has not loaded: show it, then reload the snapshot.
      if (env.type === "run.created") {
        const kind = str(data, "kind");
        addTimeline(
          draft,
          env,
          `${kind ? humanize(kind) : "New"} run${runNo === null ? "" : ` #${String(runNo)}`} created`,
          "idle",
          "orchestrator",
        );
      }
      draft.state = { ...draft.state, needsRefetch: true };
      return;
    }
    const run = state.run;
    switch (env.type) {
      case "run.status_changed": {
        const to = str(data, "to") ?? run.status;
        draft.state = {
          ...draft.state,
          run: { ...run, status: to as RunStatus, updated_at: env.ts },
        };
        const entry = runStatusEntry(runNo ?? run.run_no, to);
        addTimeline(draft, env, entry.text, entry.tone, "orchestrator");
        break;
      }
      case "run.phase_changed": {
        const to = str(data, "to");
        draft.state = { ...draft.state, run: { ...run, phase: to, updated_at: env.ts } };
        if (to)
          addTimeline(
            draft,
            env,
            PHASE_TEXT[to] ?? `Phase: ${humanize(to)}`,
            "busy",
            "orchestrator",
          );
        if (to === "architecture_ready") bump(draft, "architecture");
        break;
      }
      case "run.plan_ready": {
        const total = num(data, "tasks_total") ?? num(data, "tasks");
        addTimeline(
          draft,
          env,
          `Plan ready${total === null ? "" : ` with ${String(total)} tasks`}`,
          "ok",
          "orchestrator",
        );
        draft.state = { ...draft.state, needsRefetch: true };
        break;
      }
      case "run.pause_requested":
        draft.state = {
          ...draft.state,
          run: { ...run, pause_requested_at: env.ts, pause_mode: str(data, "mode") },
        };
        addTimeline(draft, env, "Pause requested", "warn", "orchestrator");
        break;
      case "run.cancel_requested":
        draft.state = {
          ...draft.state,
          run: { ...run, cancel_requested_at: env.ts, cancel_reason: str(data, "reason") },
        };
        addTimeline(draft, env, "Stop requested", "warn", "orchestrator");
        break;
      case "run.analysis_ready": {
        const requirements = num(data, "requirements");
        const conflicts = num(data, "open_conflicts") ?? 0;
        const ambiguities = num(data, "ambiguities") ?? 0;
        const attention = conflicts + ambiguities > 0;
        addTimeline(
          draft,
          env,
          `Analysis ready: ${String(requirements ?? "?")} requirements${attention ? `, ${String(conflicts)} conflicts and ${String(ambiguities)} ambiguities to review` : ""}`,
          attention ? "warn" : "ok",
          "requirements_analyst",
        );
        bump(draft, "requirements");
        break;
      }
      case "run.baseline_started":
        // A modernize run measures the untouched code before it plans (15 §14).
        addTimeline(
          draft,
          env,
          "Measuring the untouched code: build, start and every test suite",
          "busy",
          "orchestrator",
        );
        break;
      case "run.baseline_recorded": {
        const gates = isData(data.gates) ? data.gates : {};
        const failing = Object.entries(gates)
          .filter(([gate, status]) => status === "fail" && gate !== "regression_tests")
          .map(([gate]) => humanize(gate).toLowerCase());
        const tests = isData(data.tests) ? data.tests : {};
        const total = num(tests, "total") ?? 0;
        const passed = num(tests, "passed") ?? 0;
        const known = strings(tests, "known").length;
        const parts = [
          total === 0
            ? "no tests"
            : `${String(passed)} of ${String(total)} test${total === 1 ? "" : "s"} pass`,
          ...(known > 0 ? [`${String(known)} known failures`] : []),
          ...(failing.length > 0 ? [`fails ${failing.join(", ")}`] : []),
        ];
        addTimeline(
          draft,
          env,
          `Baseline recorded: ${parts.join("; ")}`,
          failing.length > 0 || known > 0 || total === 0 ? "warn" : "ok",
          "orchestrator",
        );
        break;
      }
      case "run.triage_requested":
        addTimeline(
          draft,
          env,
          `Orchestrator is triaging failing work (round ${String(num(data, "round") ?? 1)})`,
          "warn",
          "orchestrator",
        );
        break;
      case "run.triaged": {
        const decision = str(data, "decision");
        const summary = str(data, "summary");
        addTimeline(
          draft,
          env,
          `Triage round ${String(num(data, "round") ?? 1)}: ${decision ? humanize(decision).toLowerCase() : "decided"}${summary ? `. ${summary}` : ""}`,
          decision === "applied" ? "ok" : "idle",
          "orchestrator",
        );
        break;
      }
      case "run.replanned": {
        const count = (key: string) => strings(data, key).length;
        addTimeline(
          draft,
          env,
          `Plan updated to v${String(num(data, "plan_version") ?? "?")}: ${String(count("added"))} added, ${String(count("modified"))} changed, ${String(count("removed"))} removed`,
          "busy",
          "orchestrator",
        );
        draft.state = { ...draft.state, needsRefetch: true };
        break;
      }
      case "run.clock_paused": {
        // Nothing ticked the run for gap_s (the host slept or the platform was down): the
        // server moved started_at past the gap, so the outage does not count against the run's
        // wall clock (08 §A7). The same move here keeps the elapsed time honest until a reload.
        const gap = num(data, "gap_s");
        const started = run.started_at === null ? Number.NaN : Date.parse(run.started_at);
        const moved =
          gap !== null && Number.isFinite(started)
            ? new Date(started + gap * 1000).toISOString()
            : run.started_at;
        draft.state = { ...draft.state, run: { ...run, started_at: moved } };
        addTimeline(
          draft,
          env,
          `Wall clock paused for ${formatDuration(gap)}: the platform was not running, so that time does not count against this run's limit`,
          "idle",
          "orchestrator",
        );
        break;
      }
      case "run.completed": {
        const status = str(data, "status") ?? run.status;
        draft.state = {
          ...draft.state,
          run: { ...run, status: status as RunStatus, completed_at: env.ts },
        };
        const entry = runStatusEntry(run.run_no, status);
        addTimeline(draft, env, entry.text, entry.tone, "orchestrator");
        break;
      }
      default:
        break;
    }
    draft.roles.add("orchestrator");
    return;
  }

  if (isOtherRun(state, env)) return;

  switch (env.type) {
    case "task.created": {
      const runId = env.run_id ?? state.run?.id ?? "";
      const batch = records(data, "tasks");
      const items = batch.length > 0 ? batch : [data];
      let tasks = draft.state.tasks;
      for (const item of items) {
        const id = str(item, "id") ?? str(item, "task_id") ?? env.task_id;
        if (!id || tasks[id]) continue;
        const task = stubTask(id, runId, item);
        tasks = { ...tasks, [id]: task };
        draft.roles.add(task.role);
      }
      draft.state = { ...draft.state, tasks, needsRefetch: true };
      break;
    }
    case "task.status_changed": {
      const id = env.task_id ?? str(data, "task_id");
      if (!id) break;
      let task = draft.state.tasks[id];
      if (!task) {
        task = stubTask(id, env.run_id ?? state.run?.id ?? "", data);
        draft.state = {
          ...draft.state,
          tasks: { ...draft.state.tasks, [id]: task },
          needsRefetch: true,
        };
      }
      const to = (str(data, "to") ?? task.status) as TaskStatus;
      const attempt = num(data, "attempt");
      const reason = str(data, "reason") ?? str(data, "blocked_reason") ?? str(data, "wait_reason");
      updateTask(draft, id, {
        status: to,
        wait_reason: to === "waiting" ? (str(data, "wait_reason") ?? str(data, "reason")) : null,
        blocked_reason: to === "blocked" ? reason : task.blocked_reason,
        ...(attempt === null ? {} : { attempt_count: attempt }),
        ...(to === "running" && !task.started_at ? { started_at: env.ts } : {}),
        ...(TERMINAL_TASK.has(to) ? { completed_at: env.ts } : {}),
      });
      draft.state = {
        ...draft.state,
        taskChangedAt: { ...draft.state.taskChangedAt, [id]: env.ts },
      };
      const updated = draft.state.tasks[id];
      const entry = taskStatusEntry(updated, to, reason);
      addTimeline(draft, env, entry.text, entry.tone, updated?.role ?? null);
      if (updated) {
        addActivity(draft, updated.role, {
          id: env.id,
          ts: env.ts,
          text: entry.text,
          tone: entry.tone,
          kind: "status",
        });
      }
      break;
    }
    case "task.committed": {
      const task = env.task_id ? draft.state.tasks[env.task_id] : undefined;
      const paths = strings(data, "paths");
      const insertions = num(data, "insertions");
      const deletions = num(data, "deletions");
      addFiles(
        draft,
        paths.map((path, i) => ({
          key: `${env.id}:${String(i)}`,
          path,
          role: task?.role ?? null,
          taskId: env.task_id,
          ts: env.ts,
          kind: "commit" as const,
          summary: task ? `Committed by ${roleInfo(task.role).name}` : "Committed",
          insertions: null,
          deletions: null,
        })),
      );
      const stats =
        insertions === null ? "" : ` (+${String(insertions)} −${String(deletions ?? 0)})`;
      addTimeline(
        draft,
        env,
        `${task ? roleInfo(task.role).name : "Agent"} committed ${String(paths.length)} file${paths.length === 1 ? "" : "s"}${stats}`,
        "ok",
        task?.role ?? null,
      );
      break;
    }
    case "task.lease_lost": {
      const task = env.task_id ? draft.state.tasks[env.task_id] : undefined;
      addTimeline(
        draft,
        env,
        `${taskLabel(task)} lost its worker; it will be rescheduled`,
        "warn",
        task?.role ?? null,
      );
      break;
    }
    case "agent.started": {
      const exec = ensureExecution(draft, env, data);
      if (!exec) break;
      const name = roleInfo(exec.role).name;
      const attempt = exec.attempt && exec.attempt > 1 ? ` (attempt ${String(exec.attempt)})` : "";
      const model = exec.model ? ` on ${exec.model}` : "";
      const text = `${name} started${attempt}${model}`;
      addActivity(draft, exec.role, { id: env.id, ts: env.ts, text, tone: "busy", kind: "agent" });
      if (exec.escalated)
        addTimeline(draft, env, `${name} escalated to a stronger model${model}`, "warn", exec.role);
      break;
    }
    case "agent.step": {
      const exec = ensureExecution(draft, env, data);
      if (!exec) break;
      const turn = num(data, "turn");
      updateExecution(draft, exec.id, (e) => ({ ...e, turns: turn ?? e.turns + 1 }));
      break;
    }
    case "agent.tool_call": {
      const exec = ensureExecution(draft, env, data);
      if (!exec) break;
      const tool = str(data, "tool") ?? "tool";
      const summary = str(data, "summary") ?? tool;
      const status = str(data, "status") ?? "ok";
      updateExecution(draft, exec.id, (e) => ({
        ...e,
        // The api reports a call once, when it ends; a "started" event, when sent, counts first.
        toolTurns:
          status === "started" || e.lastTool?.status !== "started" ? e.toolTurns + 1 : e.toolTurns,
        lastTool: { tool, summary, status, ts: env.ts, durationMs: num(data, "duration_ms") },
      }));
      if (status !== "started") {
        addActivity(draft, exec.role, {
          id: env.id,
          ts: env.ts,
          text: summary,
          tone: status === "error" ? "fail" : "idle",
          kind: "tool",
        });
      }
      const path = pathFromToolSummary(tool, summary);
      if (path && status !== "error") {
        addFiles(draft, [
          {
            key: env.id,
            path,
            role: exec.role,
            taskId: exec.taskId,
            ts: env.ts,
            kind: "edit",
            summary,
            insertions: null,
            deletions: null,
          },
        ]);
      }
      break;
    }
    case "agent.message": {
      const exec = ensureExecution(draft, env, data);
      if (!exec) break;
      const kind = str(data, "kind") ?? "agent_note";
      const preview = str(data, "preview") ?? "";
      updateExecution(draft, exec.id, (e) => ({
        ...e,
        lastMessage: { kind, preview, ts: env.ts },
      }));
      addActivity(draft, exec.role, {
        id: env.id,
        ts: env.ts,
        text: preview,
        tone: "idle",
        kind: "message",
      });
      if (kind === "request_change") {
        addTimeline(
          draft,
          env,
          `${roleInfo(exec.role).name} asked for a change: ${preview}`,
          "warn",
          exec.role,
        );
      }
      break;
    }
    case "agent.completed": {
      const exec = ensureExecution(draft, env, data);
      if (!exec) break;
      const status = str(data, "status") ?? "completed";
      const errorCode = str(data, "error_code");
      updateExecution(draft, exec.id, (e) => ({
        ...e,
        status,
        completedAt: env.ts,
        toolTurns: num(data, "tool_turns") ?? e.toolTurns,
        errorCode,
      }));
      const failed = status !== "completed" && status !== "succeeded";
      const text = failed
        ? `${roleInfo(exec.role).name} attempt ended: ${errorCode ?? status}`
        : `${roleInfo(exec.role).name} finished its attempt`;
      addActivity(draft, exec.role, {
        id: env.id,
        ts: env.ts,
        text,
        tone: failed ? "fail" : "ok",
        kind: "agent",
      });
      break;
    }
    case "llm.usage": {
      const exec = ensureExecution(draft, env, data);
      if (!exec) break;
      updateExecution(draft, exec.id, (e) => ({
        ...e,
        model: str(data, "model") ?? e.model,
        tier: str(data, "tier") ?? e.tier,
        usage: {
          input: e.usage.input + (num(data, "input_tokens") ?? 0),
          output: e.usage.output + (num(data, "output_tokens") ?? 0),
          cacheRead: e.usage.cacheRead + (num(data, "cache_read_input_tokens") ?? 0),
          cacheWrite: e.usage.cacheWrite + (num(data, "cache_write_input_tokens") ?? 0),
          costUsd: e.usage.costUsd + (num(data, "cost_usd") ?? 0),
          calls: e.usage.calls + 1,
        },
      }));
      break;
    }
    case "gate.started": {
      const gate = str(data, "gate_type") ?? "gate";
      draft.state = {
        ...draft.state,
        gates: {
          ...draft.state.gates,
          [gate]: { gateType: gate, status: "running", blocking: null, blockers: null, ts: env.ts },
        },
      };
      addTimeline(draft, env, `${humanize(gate)} gate running`, "busy", null);
      break;
    }
    case "gate.completed": {
      const gate = str(data, "gate_type") ?? "gate";
      const status = str(data, "status") ?? "unknown";
      draft.state = {
        ...draft.state,
        gates: {
          ...draft.state.gates,
          [gate]: {
            gateType: gate,
            status,
            blocking: bool(data, "blocking"),
            blockers: num(data, "blockers_count"),
            ts: env.ts,
          },
        },
      };
      const tone: Tone =
        status === "pass" || status === "passed"
          ? "ok"
          : status === "fail" || status === "failed"
            ? "fail"
            : "warn";
      const verb =
        tone === "ok" ? "passed" : tone === "fail" ? "failed" : humanize(status).toLowerCase();
      addTimeline(draft, env, `${humanize(gate)} gate ${verb}`, tone, null);
      break;
    }
    case "test.run_started": {
      const id = str(data, "test_run_id") ?? env.id;
      const suite = str(data, "suite_kind") ?? "tests";
      draft.state = {
        ...draft.state,
        tests: {
          ...draft.state.tests,
          [id]: {
            id,
            suite,
            framework: str(data, "framework"),
            status: "running",
            total: null,
            failed: null,
            coverage: null,
            ts: env.ts,
          },
        },
      };
      addTimeline(draft, env, `${humanize(suite)} tests executing`, "busy", "testing");
      break;
    }
    case "test.run_completed": {
      const id = str(data, "test_run_id") ?? env.id;
      const prior = draft.state.tests[id];
      const status = str(data, "status") ?? "completed";
      const total = num(data, "tests_total");
      const failedCount = num(data, "tests_failed");
      draft.state = {
        ...draft.state,
        tests: {
          ...draft.state.tests,
          [id]: {
            id,
            suite: prior?.suite ?? "tests",
            framework: prior?.framework ?? null,
            status,
            total,
            failed: failedCount,
            coverage: num(data, "coverage_line_pct"),
            ts: env.ts,
          },
        },
      };
      const failedRun = (failedCount ?? 0) > 0 || status === "failed" || status === "error";
      const suite = humanize(prior?.suite ?? "test");
      addTimeline(
        draft,
        env,
        failedRun
          ? `${suite} tests failed (${String(failedCount ?? "?")} of ${String(total ?? "?")})`
          : `${suite} tests passed${total === null ? "" : ` (${String(total)})`}`,
        failedRun ? "fail" : "ok",
        "testing",
      );
      break;
    }
    case "preview.status_changed": {
      const id = str(data, "preview_id") ?? env.id;
      const service = str(data, "service_name") ?? "app";
      const to = str(data, "to") ?? "unknown";
      draft.state = {
        ...draft.state,
        previews: {
          ...draft.state.previews,
          [id]: {
            id,
            service,
            status: to,
            ts: env.ts,
            lastError: draft.state.previews[id]?.lastError ?? null,
          },
        },
      };
      addTimeline(
        draft,
        env,
        `Preview ${service}: ${humanize(to).toLowerCase()}`,
        to === "running" ? "ok" : to === "failed" ? "fail" : "idle",
        "devops",
      );
      break;
    }
    case "preview.runtime_error": {
      const id = str(data, "preview_id") ?? env.id;
      const prior = draft.state.previews[id];
      const message = str(data, "message") ?? "Runtime error";
      draft.state = {
        ...draft.state,
        previews: {
          ...draft.state.previews,
          [id]: {
            id,
            service: prior?.service ?? "app",
            status: prior?.status ?? "running",
            ts: env.ts,
            lastError: message,
          },
        },
      };
      addTimeline(draft, env, `Preview runtime error: ${message}`, "fail", null);
      break;
    }
    case "log.lines": {
      const lines = strings(data, "lines");
      const first = num(data, "first_seq") ?? 0;
      const task = env.task_id ? draft.state.tasks[env.task_id] : undefined;
      const entries: LogEntry[] = lines.map((text, i) => ({
        key: `${env.id}:${String(i)}`,
        ts: env.ts,
        source: str(data, "source") ?? "run",
        sandboxId: str(data, "sandbox_id"),
        execId: str(data, "exec_id"),
        stream: str(data, "stream") ?? "stdout",
        seq: first + i,
        text,
        taskId: env.task_id,
        role: task?.role ?? null,
        gateType: str(data, "gate_type"),
      }));
      draft.state = { ...draft.state, logs: cap([...draft.state.logs, ...entries], LIMITS.logs) };
      break;
    }
    case "approval.requested": {
      const id = str(data, "approval_id") ?? env.id;
      const title = str(data, "title") ?? "Approval requested";
      draft.state = {
        ...draft.state,
        approvals: {
          ...draft.state.approvals,
          [id]: {
            id,
            kind: str(data, "kind") ?? "approval",
            title,
            status: "pending",
            requiredRole: str(data, "required_role"),
            ts: env.ts,
          },
        },
      };
      addTimeline(draft, env, `Approval needed: ${title}`, "warn", "orchestrator");
      bump(draft, "inbox");
      break;
    }
    case "approval.decided": {
      const id = str(data, "approval_id") ?? env.id;
      const status = str(data, "status") ?? "decided";
      const prior = draft.state.approvals[id];
      draft.state = {
        ...draft.state,
        approvals: {
          ...draft.state.approvals,
          [id]: {
            id,
            kind: prior?.kind ?? str(data, "kind") ?? "approval",
            title: prior?.title ?? "Approval",
            status,
            requiredRole: prior?.requiredRole ?? null,
            ts: env.ts,
          },
        },
      };
      addTimeline(
        draft,
        env,
        `${prior?.title ?? "Approval"}: ${status}`,
        status === "approved" ? "ok" : "warn",
        "orchestrator",
      );
      bump(draft, "inbox");
      break;
    }
    case "question.asked":
      addTimeline(
        draft,
        env,
        `Question for you: ${str(data, "question") ?? ""}`,
        "warn",
        env.task_id ? null : "orchestrator",
      );
      bump(draft, "inbox");
      break;
    case "question.answered":
      addTimeline(draft, env, "Question answered", "ok", null);
      bump(draft, "inbox");
      break;
    case "question.expired":
      addTimeline(draft, env, "A question expired without an answer", "warn", null);
      bump(draft, "inbox");
      break;
    case "agent.interrupted": {
      const exec = ensureExecution(draft, env, data);
      if (!exec) break;
      const reason = str(data, "reason");
      const text = `${roleInfo(exec.role).name} was interrupted${reason ? ` (${humanize(reason).toLowerCase()})` : ""}; the attempt continues`;
      addActivity(draft, exec.role, { id: env.id, ts: env.ts, text, tone: "warn", kind: "agent" });
      addTimeline(draft, env, text, "warn", exec.role);
      break;
    }
    case "requirement.created":
    case "requirement.updated":
      bump(draft, "requirements");
      break;
    case "architecture.recorded": {
      // `architecture_id`, `version`, `modules` (a count); the requirements gain `module_key`.
      const version = num(data, "version");
      const modules = num(data, "modules");
      const parts = [
        `Architecture${version === null ? "" : ` version ${String(version)}`} recorded`,
        modules === null ? "" : ` with ${String(modules)} module${modules === 1 ? "" : "s"}`,
      ];
      addTimeline(draft, env, parts.join(""), "ok", "architect");
      bump(draft, "architecture");
      bump(draft, "requirements");
      break;
    }
    case "budget.warning":
    case "budget.exhausted": {
      const level = env.type === "budget.exhausted" ? "exhausted" : "warning";
      const pct = num(data, "pct");
      draft.state = {
        ...draft.state,
        budget: {
          level,
          pct,
          spentUsd: str(data, "spent_usd"),
          limitUsd: str(data, "limit_usd"),
          scope: str(data, "scope_type"),
          ts: env.ts,
        },
      };
      addTimeline(
        draft,
        env,
        level === "exhausted"
          ? "AI budget exhausted"
          : `AI budget ${pct === null ? "warning" : `at ${String(Math.round(pct))}%`}`,
        level === "exhausted" ? "fail" : "warn",
        null,
      );
      bump(draft, "budget");
      break;
    }
    case "export.status_changed": {
      const to = str(data, "to") ?? "updated";
      addTimeline(
        draft,
        env,
        `Export ${humanize(str(data, "kind") ?? "").toLowerCase() || "job"}: ${humanize(to).toLowerCase()}`,
        to === "succeeded" ? "ok" : to === "failed" ? "fail" : "idle",
        null,
      );
      break;
    }
    case "project.checkpoint_created": {
      const no = num(data, "version_no");
      addTimeline(draft, env, `Checkpoint v${String(no ?? "?")} created`, "ok", null);
      break;
    }
    case "document.status_changed": {
      // `from`, `to`, `error` (problem detail or null).
      if (str(data, "to") === "failed") {
        const error = data.error;
        const code =
          typeof error === "object" &&
          error !== null &&
          "code" in error &&
          typeof error.code === "string"
            ? ` (${humanize(error.code).toLowerCase()})`
            : "";
        addTimeline(draft, env, `Document ingestion failed${code}`, "fail", null);
      }
      bump(draft, "documents");
      break;
    }
    case "document.uploaded":
      addTimeline(
        draft,
        env,
        `Document uploaded: ${str(data, "filename") ?? "file"}`,
        "idle",
        null,
      );
      bump(draft, "documents");
      break;
    case "document.ingested": {
      // `chunks`, `token_count`, `page_count`, `injection_verdict` (null for a duplicate).
      const chunks = num(data, "chunks");
      const verdict = str(data, "injection_verdict");
      const size = chunks === null ? "" : `: ${String(chunks)} chunk${chunks === 1 ? "" : "s"}`;
      const text =
        verdict === "critical"
          ? `Document ingested${size}; the injection scan quarantined suspicious text`
          : verdict === "warning"
            ? `Document ingested${size}; the injection scan flagged some text`
            : `Document ingested${size}`;
      addTimeline(
        draft,
        env,
        text,
        verdict === "critical" || verdict === "warning" ? "warn" : "ok",
        null,
      );
      bump(draft, "documents");
      break;
    }
    case "document.chunk_released": {
      // `document_id`, `chunk_id`, `ordinal`, `quarantined_chunks` (left in the document).
      const left = num(data, "quarantined_chunks");
      const rest =
        left === null
          ? ""
          : left === 0
            ? "; nothing is quarantined now"
            : `; ${String(left)} still quarantined`;
      addTimeline(draft, env, `A quarantined chunk was released to agents${rest}`, "warn", null);
      bump(draft, "documents");
      break;
    }
    case "project.status_changed": {
      const to = str(data, "to");
      if (to)
        addTimeline(draft, env, `Project status: ${humanize(to).toLowerCase()}`, "idle", null);
      break;
    }
    default:
      break;
  }
}

/** Apply a batch of envelopes in id order; returns the same object when nothing changed. */
export function applyEvents(state: ExecutionState, events: EventEnvelope[]): ExecutionState {
  if (events.length === 0) return state;
  const draft: Draft = { state, roles: new Set(), timeline: [], activity: new Map() };
  for (const env of events) applyOne(draft, env);
  let next = draft.state;
  const last = events[events.length - 1];
  next = { ...next, lastEventId: last?.id ?? next.lastEventId };
  if (draft.timeline.length > 0) {
    next = { ...next, timeline: cap([...next.timeline, ...draft.timeline], LIMITS.timeline) };
  }
  if (draft.activity.size > 0) {
    const activity = { ...next.activity };
    for (const [role, items] of draft.activity) {
      activity[role] = cap([...(activity[role] ?? []), ...items], LIMITS.activityPerRole);
    }
    next = { ...next, activity };
  }
  if (draft.roles.size > 0) next = { ...next, agents: deriveAgents(next, draft.roles) };
  return next;
}
