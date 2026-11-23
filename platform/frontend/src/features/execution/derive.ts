/**
 * Agent views from execution state (pure). The robot of a role reflects that role's current task:
 * the API defines agent status as derived from the role's task status, never set on its own
 * (13 §2.12). Agent events refine *what kind* of work a running agent is doing.
 */
import type { Run, Task, TaskStatus } from "@/api/contract";
import type {
  AgentView,
  ExecutionInfo,
  ExecutionState,
  Placement,
  RobotState,
} from "@/features/execution/model";
import { roleInfo, ROLES } from "@/features/execution/roles";

// Lower rank = more important to show as the role's current task.
const RANK: Partial<Record<string, number>> & Record<TaskStatus, number> = {
  running: 0,
  retrying: 1,
  waiting: 2,
  failed: 3,
  blocked: 3,
  ready: 4,
  pending: 5,
  completed: 6,
  skipped: 7,
  cancelled: 7,
};

function rank(status: string): number {
  return (RANK as Partial<Record<string, number>>)[status] ?? 8;
}

function latest(a: string | null, b: string | null): number {
  return (b ?? "").localeCompare(a ?? "");
}

/** The task a role's robot represents right now. */
export function currentTask(tasks: Task[]): Task | null {
  let best: Task | null = null;
  for (const task of tasks) {
    if (!best) {
      best = task;
      continue;
    }
    const diff = rank(task.status) - rank(best.status);
    if (diff < 0) best = task;
    else if (diff === 0) {
      // Among finished tasks, the most recent one; among open ones, the highest priority.
      const tie =
        rank(task.status) >= 6
          ? latest(best.completed_at, task.completed_at)
          : best.priority - task.priority;
      if (tie > 0) best = task;
    }
  }
  return best;
}

const TEST_COMMAND =
  /\b(test|tests|pytest|vitest|jest|playwright|phpunit|go test|cargo test|mocha)\b/i;

export function isTestActivity(summary: string | undefined): boolean {
  return summary ? TEST_COMMAND.test(summary) : false;
}

/** `fs.apply_patch backend/app/cart.py (+12 −3)` → `backend/app/cart.py`. */
export function pathFromToolSummary(tool: string, summary: string): string | null {
  if (!tool.startsWith("fs.")) return null;
  const rest = summary.startsWith(tool) ? summary.slice(tool.length).trim() : summary.trim();
  const token = rest.split(/\s+/)[0] ?? "";
  if (!token || token.startsWith("(")) return null;
  return /[./]/.test(token) ? token : null;
}

const RUNNING_LABEL: Record<RobotState, string> = {
  idle: "Idle",
  working: "Working",
  thinking: "Thinking",
  collaborating: "Collaborating",
  reviewing: "Reviewing",
  testing: "Testing",
  debugging: "Debugging",
  completed: "Done",
  failed: "Failed",
  waiting: "Waiting",
};

function runningState(role: string, exec: ExecutionInfo | null): RobotState {
  const info = roleInfo(role);
  const tool = exec?.lastTool ?? null;
  const message = exec?.lastMessage ?? null;
  if (message?.kind === "request_change" && (!tool || message.ts >= tool.ts)) {
    return "collaborating";
  }
  if (role === "testing" || (tool && isTestActivity(tool.summary))) {
    return "testing";
  }
  if (role === "debugging") return "debugging";
  if (info.kind === "judge") return "reviewing";
  if (tool?.status === "started") return "working";
  if (info.kind === "planner" || info.kind === "analyst") return "thinking";
  if (!exec || (exec.toolTurns === 0 && !tool)) return "thinking";
  return "working";
}

const DOING_MAX = 34;

function short(text: string): string {
  return text.length <= DOING_MAX ? text : `${text.slice(0, DOING_MAX - 1)}…`;
}

/**
 * What the agent's last tool call says it is doing, in a person's words: `fs.apply_patch
 * app/cart.py` → "Editing cart.py". Null when there is no call yet or the tool is unknown.
 */
export function doingLabel(tool: { tool: string; summary: string } | null): string | null {
  if (!tool) return null;
  const name = tool.tool;
  const rest = tool.summary.startsWith(name) ? tool.summary.slice(name.length).trim() : "";
  const file = rest.split(/\s+/)[0]?.split("/").pop() ?? "";
  if (name === "fs.write_new") return short(file ? `Writing ${file}` : "Writing a file");
  if (name === "fs.apply_patch" || name === "fs.write") {
    return short(file ? `Editing ${file}` : "Editing a file");
  }
  if (name === "fs.read") return short(file ? `Reading ${file}` : "Reading the code");
  if (name.startsWith("fs.") || name.startsWith("code.")) return "Reading the code";
  if (name.startsWith("context.")) return "Reading the project brief";
  if (name.startsWith("git.")) return "Checking its changes";
  if (name === "task.report") return "Writing its report";
  if (name === "e2e.run") return "Testing in a browser";
  if (name.startsWith("exec.")) {
    if (isTestActivity(rest)) return "Running the tests";
    if (/\b(tsc|build|compile|mypy|ruff|eslint|lint)\b/i.test(rest)) return "Checking the build";
    if (/\b(install|ci)\b/i.test(rest)) return "Installing dependencies";
    return "Running a command";
  }
  return null;
}

function waitLabel(reason: string | null): string {
  switch (reason) {
    case "approval":
      return "Waiting for approval";
    case "question":
    case "human_input":
      return "Waiting for your answer";
    case "budget":
      return "Waiting for budget";
    case "file_lease":
    case "lease":
      return "Waiting for files";
    case "capacity":
      return "Waiting for a slot";
    case null:
      return "Waiting";
    default:
      return `Waiting: ${reason.replace(/_/g, " ")}`;
  }
}

interface Shape {
  robot: RobotState;
  placement: Placement;
  label: string;
}

/**
 * Placement follows the work: an agent sits in its department room only while it has a task in
 * hand (running, or paused mid-task on an answer or a file). Queued, finished, failed and unused
 * agents wait in the hall (the command center's lounge) until their next task starts.
 */
function shapeForTask(task: Task, exec: ExecutionInfo | null): Shape {
  switch (task.status) {
    case "running": {
      const robot = runningState(task.role, exec);
      return {
        robot,
        placement: robot === "collaborating" ? "meeting" : "desk",
        label:
          robot === "collaborating"
            ? RUNNING_LABEL[robot]
            : (doingLabel(exec?.lastTool ?? null) ?? RUNNING_LABEL[robot]),
      };
    }
    case "retrying":
      return {
        robot: "failed",
        placement: "lounge",
        label: `Retrying ${String(task.attempt_count)}/${String(task.max_attempts)}`,
      };
    case "waiting":
      return { robot: "waiting", placement: "desk", label: waitLabel(task.wait_reason) };
    case "failed":
      return { robot: "failed", placement: "lounge", label: "Failed" };
    case "blocked":
      return { robot: "failed", placement: "lounge", label: "Blocked" };
    case "ready":
      return { robot: "waiting", placement: "lounge", label: "Queued" };
    case "pending":
      return { robot: "waiting", placement: "lounge", label: "Waiting on dependencies" };
    case "completed":
      return { robot: "completed", placement: "lounge", label: "Done" };
    case "skipped":
      return { robot: "idle", placement: "lounge", label: "Skipped" };
    case "cancelled":
      return { robot: "idle", placement: "lounge", label: "Cancelled" };
    default:
      return { robot: "idle", placement: "lounge", label: String(task.status) };
  }
}

/** The orchestrator has no task of its own in most runs; it reflects the run itself. */
function shapeForRun(run: Run | null): Shape {
  if (!run) return { robot: "idle", placement: "lounge", label: "No run yet" };
  switch (run.status) {
    case "queued":
      return { robot: "thinking", placement: "desk", label: "Preparing run" };
    case "running":
      return {
        robot: "working",
        placement: "desk",
        label: `Coordinating run #${String(run.run_no)}`,
      };
    case "waiting_approval":
      return { robot: "waiting", placement: "desk", label: "Waiting for approval" };
    case "paused":
      return { robot: "waiting", placement: "desk", label: "Paused" };
    case "budget_exhausted":
      return { robot: "failed", placement: "desk", label: "Budget exhausted" };
    case "completed":
      return { robot: "completed", placement: "desk", label: "Run completed" };
    case "failed":
      return { robot: "failed", placement: "desk", label: "Run failed" };
    case "cancelled":
      return { robot: "idle", placement: "lounge", label: "Run cancelled" };
    default:
      return { robot: "idle", placement: "lounge", label: String(run.status) };
  }
}

export function tasksByRole(tasks: Record<string, Task>): Map<string, Task[]> {
  const map = new Map<string, Task[]>();
  for (const task of Object.values(tasks)) {
    const list = map.get(task.role);
    if (list) list.push(task);
    else map.set(task.role, [task]);
  }
  return map;
}

/** Follow-up task kinds that one agent raises for another, and the key prefix that names the
 * task they came from (aifp/orchestrator/followups.py). */
const HANDOFF_PREFIX: Record<string, (requesterKey: string) => string> = {
  change_request: (key) => `cr-${key}-`,
  conflict_resolution: (key) => `resolve-${key}-a`,
};

/**
 * The real discussions of a run, role → the role it is talking with. A discussion is a change
 * request (or a merge conflict to resolve) that one agent has raised for another and that is
 * agreed but not started yet: the two meet in the meeting room until the owner starts the
 * follow-up, then each goes back to its own work. An agent busy with a running task never leaves
 * it for a meeting.
 */
export function discussions(tasks: Record<string, Task>): Map<string, string> {
  const all = Object.values(tasks);
  const busy = new Set(all.filter((t) => t.status === "running").map((t) => t.role));
  const pairs = new Map<string, string>();
  for (const follow of all) {
    const prefix = HANDOFF_PREFIX[follow.inserted_cause];
    if (!prefix || (follow.status !== "pending" && follow.status !== "ready")) continue;
    // The longest matching key, so `cr-api-1` is not taken for a request of task `api-1-x`.
    let requester: Task | null = null;
    for (const t of all) {
      if (t.id === follow.id || !follow.key.startsWith(prefix(t.key))) continue;
      if (!requester || t.key.length > requester.key.length) requester = t;
    }
    if (!requester || requester.role === follow.role) continue;
    if (follow.inserted_cause === "change_request" && requester.status !== "waiting") continue;
    const a = requester.role;
    const b = follow.role;
    if (busy.has(a) || busy.has(b) || pairs.has(a) || pairs.has(b)) continue;
    pairs.set(a, b);
    pairs.set(b, a);
  }
  return pairs;
}

export function deriveAgent(
  role: string,
  roleTasks: Task[],
  state: Pick<
    ExecutionState,
    "run" | "executions" | "executionByTask" | "executionByRole" | "taskChangedAt" | "files"
  >,
  previous?: AgentView,
  partner: string | null = null,
): AgentView {
  const task = currentTask(roleTasks);
  const execId = task
    ? (state.executionByTask[task.id] ?? null)
    : (state.executionByRole[role] ?? null);
  const exec = execId ? (state.executions[execId] ?? null) : null;
  const liveExec = task && exec?.taskId === task.id ? exec : null;

  let shape: Shape;
  if (task) shape = shapeForTask(task, liveExec);
  else if (role === "orchestrator") shape = shapeForRun(state.run);
  else
    shape = { robot: "idle", placement: "lounge", label: state.run ? "Not in this run" : "Idle" };
  if (partner && task?.status !== "running") {
    shape = {
      robot: "collaborating",
      placement: "meeting",
      label: `Discussing a change with ${roleInfo(partner).name}`,
    };
  }

  let completed = 0;
  let failed = 0;
  let running = 0;
  let open = 0;
  let countable = 0;
  for (const t of roleTasks) {
    if (t.status === "skipped" || t.status === "cancelled") continue;
    countable += 1;
    if (t.status === "completed") completed += 1;
    else if (t.status === "failed" || t.status === "blocked") failed += 1;
    else {
      open += 1;
      if (t.status === "running") running += 1;
    }
  }

  // A role with a finished task but more work queued is not "done" yet.
  if (task?.status === "completed" && open > 0) {
    shape = { robot: "waiting", placement: "lounge", label: "Waiting on dependencies" };
  }

  const tool = liveExec?.lastTool ?? null;
  const fileFromTool = tool ? pathFromToolSummary(tool.tool, tool.summary) : null;
  const fileTouch = state.files.find((f) => f.role === role) ?? null;
  const activity =
    liveExec?.lastMessage && (!tool || liveExec.lastMessage.ts >= tool.ts)
      ? liveExec.lastMessage.preview
      : (tool?.summary ?? task?.title ?? null);

  const since =
    previous?.robot === shape.robot && previous.taskId === (task?.id ?? null)
      ? previous.since
      : task
        ? (state.taskChangedAt[task.id] ?? task.started_at ?? null)
        : (state.run?.updated_at ?? null);

  const view: AgentView = {
    role,
    robot: shape.robot,
    placement: shape.placement,
    label: shape.label,
    taskId: task?.id ?? null,
    totals: { total: countable, completed, failed, running, open },
    progress: countable > 0 ? completed / countable : null,
    executionId: liveExec?.id ?? execId,
    activity,
    file: fileFromTool ?? fileTouch?.path ?? null,
    since,
  };
  return previous && sameView(previous, view) ? previous : view;
}

function sameView(a: AgentView, b: AgentView): boolean {
  return (
    a.robot === b.robot &&
    a.placement === b.placement &&
    a.label === b.label &&
    a.taskId === b.taskId &&
    a.progress === b.progress &&
    a.executionId === b.executionId &&
    a.activity === b.activity &&
    a.file === b.file &&
    a.since === b.since &&
    a.totals.total === b.totals.total &&
    a.totals.completed === b.totals.completed &&
    a.totals.failed === b.totals.failed &&
    a.totals.running === b.totals.running &&
    a.totals.open === b.totals.open
  );
}

/** Every roster role plus any unknown role the backend reported. */
export function allRoles(tasks: Record<string, Task>): string[] {
  const roles: string[] = ROLES.map((r) => r.role);
  for (const task of Object.values(tasks)) {
    if (!roles.includes(task.role)) roles.push(task.role);
  }
  return roles;
}

/**
 * Recompute views for `roles` (or all), keeping unchanged views by reference so components that
 * subscribe to one agent do not re-render when another changes.
 */
export function deriveAgents(
  state: ExecutionState,
  roles?: Iterable<string>,
): ExecutionState["agents"] {
  const byRole = tasksByRole(state.tasks);
  const pairs = discussions(state.tasks);
  const targets = roles ? new Set(roles) : new Set(allRoles(state.tasks));
  if (roles) {
    // A discussion moves two agents, and its end releases both: recompute every agent that is
    // in one now or was in the meeting room before.
    for (const role of pairs.keys()) targets.add(role);
    for (const view of Object.values(state.agents)) {
      if (view.placement === "meeting") targets.add(view.role);
    }
  }
  let changed = false;
  const next: ExecutionState["agents"] = { ...state.agents };
  for (const role of targets) {
    const view = deriveAgent(
      role,
      byRole.get(role) ?? [],
      state,
      state.agents[role],
      pairs.get(role) ?? null,
    );
    if (view !== state.agents[role]) {
      next[role] = view;
      changed = true;
    }
  }
  return changed ? next : state.agents;
}
