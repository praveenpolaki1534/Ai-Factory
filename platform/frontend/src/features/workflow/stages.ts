/**
 * The twelve delivery stages, derived from the run's tasks (pure). A stage is the set of tasks
 * whose `task_type` belongs to it (planner task types, `orchestrator/plan.py`); its status,
 * progress, duration, dependencies and outputs come from those tasks and the plan edges.
 */
import type { PlanEdge, Run, Task } from "@/api/contract";
import type { FileTouch } from "@/features/execution/model";

export type StageId =
  | "requirements"
  | "architecture"
  | "database"
  | "frontend"
  | "backend"
  | "integration"
  | "testing"
  | "debugging"
  | "review"
  | "security"
  | "deployment"
  | "delivery";

export interface StageDef {
  id: StageId;
  name: string;
  lead: string;
  types: readonly string[];
  /** Fallback when a task's type is not known yet (event stubs): match by role. */
  roles: readonly string[];
}

export const STAGES: readonly StageDef[] = [
  {
    id: "requirements",
    name: "Requirement analysis",
    lead: "requirements_analyst",
    types: [
      "extract_requirements",
      "research_stack",
      "analyze_repository",
      "extract_app_model",
      "impact_analysis",
    ],
    roles: ["requirements_analyst", "research"],
  },
  {
    id: "architecture",
    name: "Architecture planning",
    lead: "architect",
    types: ["design_architecture"],
    roles: ["architect"],
  },
  {
    id: "database",
    name: "Database design",
    lead: "database",
    types: ["design_database", "implement_db_migration"],
    roles: ["database"],
  },
  {
    id: "frontend",
    name: "Frontend development",
    lead: "frontend_dev",
    types: ["design_ui", "implement_frontend"],
    roles: ["uiux", "frontend_dev"],
  },
  {
    id: "backend",
    name: "Backend development",
    lead: "backend_dev",
    types: ["implement_backend", "scaffold", "migrate_module"],
    roles: ["backend_dev", "migration"],
  },
  {
    id: "integration",
    name: "API integration",
    lead: "integrator",
    types: ["integrate"],
    roles: ["integrator"],
  },
  {
    id: "testing",
    name: "Testing",
    lead: "testing",
    types: ["generate_tests"],
    roles: ["testing"],
  },
  {
    id: "debugging",
    name: "Debugging",
    lead: "debugging",
    types: ["debug_failure"],
    roles: ["debugging"],
  },
  {
    id: "review",
    name: "Code review",
    lead: "code_review",
    types: ["review_code"],
    roles: ["code_review"],
  },
  {
    id: "security",
    name: "Security review",
    lead: "security",
    types: ["security_review"],
    roles: ["security"],
  },
  {
    id: "deployment",
    name: "Deployment preparation",
    lead: "devops",
    types: ["generate_devops"],
    roles: ["devops"],
  },
  {
    id: "delivery",
    name: "Project delivery",
    lead: "documentation",
    types: ["generate_docs"],
    roles: ["documentation"],
  },
];

export type StageStatus = "not_planned" | "pending" | "active" | "waiting" | "completed" | "failed";

export interface StageView {
  def: StageDef;
  status: StageStatus;
  tasks: Task[];
  total: number;
  completed: number;
  failed: number;
  running: number;
  progress: number | null;
  startedAt: string | null;
  completedAt: string | null;
  roles: string[];
  dependsOn: StageId[];
  outputs: string[];
  /** Replaces the status label: why a stage has no tasks. */
  note: string | null;
  /** Shown beside the status, never instead of it: what happened on the way. */
  detail: string | null;
}

const BY_TYPE = new Map<string, StageId>();
const BY_ROLE = new Map<string, StageId>();
for (const stage of STAGES) {
  for (const type of stage.types) BY_TYPE.set(type, stage.id);
  for (const role of stage.roles) if (!BY_ROLE.has(role)) BY_ROLE.set(role, stage.id);
}

export function stageOf(task: Pick<Task, "task_type" | "role">): StageId | null {
  return BY_TYPE.get(task.task_type) ?? BY_ROLE.get(task.role) ?? null;
}

function statusOf(tasks: Task[]): StageStatus {
  if (tasks.length === 0) return "not_planned";
  const statuses = tasks.map((t) => t.status);
  if (statuses.some((s) => s === "running" || s === "retrying")) return "active";
  if (statuses.some((s) => s === "failed" || s === "blocked")) return "failed";
  if (statuses.some((s) => s === "waiting")) return "waiting";
  if (statuses.every((s) => s === "completed" || s === "skipped" || s === "cancelled")) {
    return statuses.some((s) => s === "completed") ? "completed" : "not_planned";
  }
  return "pending";
}

function minIso(values: (string | null)[]): string | null {
  const present = values.filter((v): v is string => v !== null);
  return present.length === 0 ? null : present.reduce((a, b) => (a < b ? a : b));
}

function maxIso(values: (string | null)[]): string | null {
  const present = values.filter((v): v is string => v !== null);
  return present.length === 0 ? null : present.reduce((a, b) => (a > b ? a : b));
}

export function deriveStages(
  tasks: readonly Task[],
  edges: readonly PlanEdge[],
  files: readonly FileTouch[],
  run: Pick<Run, "status"> | null,
): StageView[] {
  const grouped = new Map<StageId, Task[]>();
  const stageByTask = new Map<string, StageId>();
  for (const task of tasks) {
    const id = stageOf(task);
    if (!id) continue;
    stageByTask.set(task.id, id);
    const list = grouped.get(id);
    if (list) list.push(task);
    else grouped.set(id, [task]);
  }
  const deps = new Map<StageId, Set<StageId>>();
  for (const edge of edges) {
    const from = stageByTask.get(edge.from);
    const to = stageByTask.get(edge.to);
    if (!from || !to || from === to) continue;
    if (!deps.has(to)) deps.set(to, new Set());
    deps.get(to)?.add(from);
  }

  return STAGES.map((def) => {
    const all = grouped.get(def.id) ?? [];
    // A run completes only when its final checkpoint passes. A task still blocked or failed
    // then was replaced by other tasks during the run (a re-plan splits a task that ran out of
    // attempts): it is not a failure of the stage.
    const replaced =
      run?.status === "completed"
        ? all.filter((t) => t.status === "failed" || t.status === "blocked")
        : [];
    const list = replaced.length > 0 ? all.filter((t) => !replaced.includes(t)) : all;
    const countable = list.filter((t) => t.status !== "skipped" && t.status !== "cancelled");
    const completed = countable.filter((t) => t.status === "completed").length;
    const failed = countable.filter((t) => t.status === "failed" || t.status === "blocked").length;
    const running = countable.filter(
      (t) => t.status === "running" || t.status === "retrying",
    ).length;
    let status = statusOf(list);
    let note: string | null = null;
    let detail: string | null = null;
    if (status === "not_planned" && def.id === "debugging") note = "Starts when a check fails";
    if (def.id === "delivery" && run?.status === "completed" && status !== "failed") {
      status = "completed";
      if (list.length === 0) note = "Run completed";
    }
    if (replaced.length > 0) {
      detail =
        replaced.length === 1
          ? "1 task was replaced during the run"
          : `${String(replaced.length)} tasks were replaced during the run`;
    }
    const taskIds = new Set(list.map((t) => t.id));
    const committed = files
      .filter((f) => f.kind === "commit" && f.taskId !== null && taskIds.has(f.taskId))
      .map((f) => f.path);
    const owned = list.filter((t) => t.status === "completed").flatMap((t) => t.owned_paths);
    const outputs = [...new Set([...committed, ...owned])];
    const done = status === "completed";
    return {
      def,
      status,
      tasks: list,
      total: countable.length,
      completed,
      failed,
      running,
      progress: countable.length > 0 ? completed / countable.length : null,
      startedAt: minIso(list.map((t) => t.started_at)),
      completedAt: done ? maxIso(list.map((t) => t.completed_at)) : null,
      roles: [...new Set(list.map((t) => t.role))],
      dependsOn: STAGES.filter((s) => deps.get(def.id)?.has(s.id)).map((s) => s.id),
      outputs,
      note,
      detail,
    };
  });
}
