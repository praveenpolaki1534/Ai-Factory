import { RotateCcw, X } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import type { PlanEdge, Task } from "@/api/contract";
import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/field";
import { tabPanelId } from "@/components/ui/tab-ids";
import { Tabs } from "@/components/ui/tabs";
import { RobotAvatar } from "@/features/agents/RobotAvatar";
import { canControlRuns, usePlan, useRetryTask, useTaskDetail } from "@/features/execution/queries";
import { isPlatformManaged, PLATFORM_MANAGED_NOTE } from "@/features/execution/progress";
import { roleInfo, tierLabel } from "@/features/execution/roles";
import { useExecution } from "@/features/execution/store";
import { useOfficeUi } from "@/features/office/office-ui";
import { RunProgress } from "@/features/office/RunProgress";
import { RunSummary } from "@/features/office/RunSummary";
import { taskStatusTone } from "@/features/projects/project-status";
import { useProject } from "@/features/projects/queries";
import {
  SkipTaskSection,
  TaskArtifactsSection,
  TaskDiffSection,
} from "@/features/tasks/TaskChanges";
import { blockedNote } from "@/features/tasks/blocked-note";
import { TaskGraph } from "@/features/tasks/TaskGraph";
import {
  TaskCostSection,
  TaskDependencySection,
  TaskIntegritySection,
} from "@/features/tasks/TaskInsights";
import { WorkflowBoard } from "@/features/workflow/WorkflowStages";
import { formatDuration, formatTime, secondsBetween } from "@/lib/format";
import { cn } from "@/lib/utils";

type View = "stages" | "tasks" | "graph";
const NO_EDGES: PlanEdge[] = [];
const NO_IDS: string[] = [];
const PREFIX = "task-manager";

/**
 * `/projects/:projectId/tasks`: stages, the task list and the dependency graph of the run.
 * `?task=<id>` opens that task's details (the link other pages use for a task).
 */
export function TaskManagerPage() {
  const { projectId = "" } = useParams();
  const [params] = useSearchParams();
  const run = useExecution((s) => s.run);
  const taskMap = useExecution((s) => s.tasks);
  const tasks = useMemo(() => Object.values(taskMap), [taskMap]);
  const plan = usePlan(projectId, run?.id ?? null);
  const edges = plan.query.data?.edges ?? NO_EDGES;
  const [view, setView] = useState<View>("stages");
  const [selected, setSelected] = useState<string | null>(() => params.get("task"));

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-4 md:p-6">
        <div>
          <h1 className="text-2xl font-semibold md:text-[1.75rem]">Task manager</h1>
          <p className="text-sm text-muted-foreground">
            The orchestrator&apos;s plan for the current run, updated live.
          </p>
        </div>
        <RunProgress />
        <RunSummary />
        <Tabs
          idPrefix={PREFIX}
          label="Task views"
          value={view}
          onChange={setView}
          items={[
            { id: "stages", label: "Stages" },
            {
              id: "tasks",
              label: "Tasks",
              badge: <span className="tabular text-xs text-muted-foreground">{tasks.length}</span>,
            },
            { id: "graph", label: "Dependency graph" },
          ]}
        />
        <div id={tabPanelId(PREFIX, view)} role="tabpanel">
          {view === "stages" ? <WorkflowBoard edges={edges} /> : null}
          {view === "tasks" ? (
            <TaskTable tasks={tasks} selected={selected} onSelect={setSelected} />
          ) : null}
          {view === "graph" ? (
            plan.available === "missing" ? (
              <WaitingOnBackend
                operation="GET /api/v1/projects/{project_id}/runs/{run_id}/plan"
                feature="The dependency graph"
                phase="P3"
              />
            ) : !run ? (
              <EmptyState title="No run yet">
                The graph appears once the orchestrator has planned a run.
              </EmptyState>
            ) : plan.query.isPending ? (
              <Skeleton className="h-64" />
            ) : plan.query.isError ? (
              <ProblemAlert error={plan.query.error} onRetry={() => void plan.query.refetch()} />
            ) : tasks.length === 0 ? (
              <EmptyState title="No tasks planned yet" />
            ) : (
              <TaskGraph tasks={tasks} edges={edges} selected={selected} onSelect={setSelected} />
            )
          ) : null}
        </div>
      </div>
      {selected ? (
        <TaskDetailPanel
          projectId={projectId}
          taskId={selected}
          edges={edges}
          onSelect={setSelected}
          onClose={() => {
            setSelected(null);
          }}
        />
      ) : null}
    </div>
  );
}

const STATUS_FILTERS = [
  "all",
  "running",
  "ready",
  "pending",
  "waiting",
  "retrying",
  "completed",
  "failed",
  "blocked",
  "skipped",
  "cancelled",
] as const;

function TaskTable({
  tasks,
  selected,
  onSelect,
}: {
  tasks: Task[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const [status, setStatus] = useState<(typeof STATUS_FILTERS)[number]>("all");
  const [role, setRole] = useState("all");
  const roles = useMemo(() => [...new Set(tasks.map((t) => t.role))].sort(), [tasks]);
  const rows = useMemo(
    () =>
      tasks
        .filter(
          (t) => (status === "all" || t.status === status) && (role === "all" || t.role === role),
        )
        .sort(
          (a, b) =>
            b.priority - a.priority || (a.started_at ?? "~").localeCompare(b.started_at ?? "~"),
        ),
    [tasks, status, role],
  );
  if (tasks.length === 0)
    return (
      <EmptyState title="No tasks yet">Tasks appear when the orchestrator plans a run.</EmptyState>
    );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Select
          aria-label="Filter by status"
          className="w-auto"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value as (typeof STATUS_FILTERS)[number]);
          }}
        >
          {STATUS_FILTERS.map((s) => (
            <option key={s} value={s}>
              {s === "all" ? "All statuses" : taskStatusTone(s).label}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Filter by agent"
          className="w-auto"
          value={role}
          onChange={(e) => {
            setRole(e.target.value);
          }}
        >
          <option value="all">All agents</option>
          {roles.map((r) => (
            <option key={r} value={r}>
              {roleInfo(r).name}
            </option>
          ))}
        </Select>
      </div>
      <div className="overflow-x-auto rounded-lg border border-border bg-card">
        <table className="w-full text-sm">
          <thead className="border-b border-border text-left text-xs text-muted-foreground">
            <tr>
              <th scope="col" className="px-3 py-2 font-medium">
                Task
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Agent
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Status
              </th>
              <th scope="col" className="px-3 py-2 text-right font-medium">
                Attempts
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Started
              </th>
              <th scope="col" className="px-3 py-2 text-right font-medium">
                Duration
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((t) => {
              const tone = taskStatusTone(t.status);
              return (
                <tr
                  key={t.id}
                  className={cn("hover:bg-muted/50", selected === t.id && "bg-accent-soft/60")}
                >
                  <td className="max-w-80 px-3 py-2">
                    <button
                      type="button"
                      className="block max-w-full truncate text-left font-medium hover:underline"
                      onClick={() => {
                        onSelect(t.id);
                      }}
                      title={t.title}
                    >
                      {t.title}
                    </button>
                    <code className="font-mono text-xs text-muted-foreground">{t.key}</code>
                  </td>
                  <td className="px-3 py-2">
                    <span className="flex items-center gap-2 whitespace-nowrap">
                      <RobotAvatar role={t.role} size={22} />
                      {roleInfo(t.role).name}
                    </span>
                  </td>
                  <td className="px-3 py-2">
                    <StatusBadge tone={tone.tone} label={tone.label} />
                  </td>
                  <td className="tabular px-3 py-2 text-right">
                    {t.attempt_count}/{t.max_attempts}
                  </td>
                  <td className="tabular px-3 py-2 whitespace-nowrap text-muted-foreground">
                    {formatTime(t.started_at)}
                  </td>
                  <td className="tabular px-3 py-2 text-right whitespace-nowrap">
                    {t.started_at
                      ? formatDuration(secondsBetween(t.started_at, t.completed_at))
                      : "–"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function TaskDetailPanel({
  projectId,
  taskId,
  edges,
  onSelect,
  onClose,
}: {
  projectId: string;
  taskId: string;
  edges: readonly PlanEdge[];
  onSelect: (id: string) => void;
  onClose: () => void;
}) {
  const live = useExecution((s) => s.tasks[taskId]);
  const tasks = useExecution((s) => s.tasks);
  const run = useExecution((s) => s.run);
  const detail = useTaskDetail(projectId, taskId);
  const project = useProject(projectId);
  const retry = useRetryTask(projectId);
  const select = useOfficeUi((s) => s.select);
  const [note, setNote] = useState("");
  const task = live ?? detail.data;
  if (!task) return null;
  const tone = taskStatusTone(task.status);
  const d = detail.data;
  const stopped = task.status === "failed" || task.status === "blocked";
  // A checkpoint's debugging task is the platform's: its check runs again by itself.
  const managed = isPlatformManaged(task);
  const canRetry = stopped && !managed && canControlRuns(project.data?.my_role);
  const blocked = task.status === "blocked" ? blockedNote(task.blocked_reason) : null;
  return (
    <aside
      aria-label="Task details"
      className="flex min-h-[24rem] flex-col border-t border-border bg-card lg:w-[400px] lg:shrink-0 lg:border-t-0 lg:border-l"
    >
      <header className="flex items-start gap-3 border-b border-border px-4 py-3">
        <RobotAvatar role={task.role} size={36} />
        <div className="min-w-0 flex-1">
          <h2 className="font-semibold">{task.title}</h2>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <StatusBadge tone={tone.tone} label={tone.label} />
            <span>{roleInfo(task.role).name}</span>
          </p>
        </div>
        <button
          type="button"
          aria-label="Close task details"
          onClick={onClose}
          className="rounded-md p-1.5 text-muted-foreground hover:bg-muted max-sm:p-3 pointer-coarse:p-3"
        >
          <X aria-hidden="true" className="size-4" />
        </button>
      </header>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 text-sm">
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
          <dt className="text-muted-foreground">Key</dt>
          <dd>
            <code className="font-mono text-xs">{task.key}</code>
          </dd>
          <dt className="text-muted-foreground">Type</dt>
          <dd>{task.task_type ? task.task_type.replace(/_/g, " ") : "–"}</dd>
          <dt className="text-muted-foreground">Attempts</dt>
          <dd className="tabular">
            {task.attempt_count} of {task.max_attempts}
          </dd>
          <dt className="text-muted-foreground">Mandatory</dt>
          <dd>{task.is_mandatory ? "Yes" : "No"}</dd>
          <dt className="text-muted-foreground">Gates</dt>
          <dd>{task.gates.length > 0 ? task.gates.join(", ").replace(/_/g, " ") : "–"}</dd>
          {d ? (
            <>
              <dt className="text-muted-foreground">Model hint</dt>
              <dd>{tierLabel(d.tier_hint)}</dd>
            </>
          ) : null}
          {task.wait_reason ? (
            <>
              <dt className="text-muted-foreground">Waiting for</dt>
              <dd>{task.wait_reason.replace(/_/g, " ")}</dd>
            </>
          ) : null}
          {task.blocked_reason ? (
            <>
              <dt className="text-muted-foreground">Blocked</dt>
              <dd>{blocked?.text ?? task.blocked_reason}</dd>
            </>
          ) : null}
          {d?.last_error ? (
            <>
              <dt className="text-muted-foreground">Last error</dt>
              <dd className="text-destructive">
                {d.last_error.message ?? d.last_error.code ?? "Error"}
              </dd>
            </>
          ) : null}
        </dl>
        {task.owned_paths.length > 0 ? (
          <section>
            <h3 className="mb-1 font-medium">Owned paths</h3>
            <ul className="space-y-0.5">
              {task.owned_paths.map((p) => (
                <li key={p} className="truncate font-mono text-xs" title={p}>
                  {p}
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        {detail.isError ? (
          <ProblemAlert error={detail.error} onRetry={() => void detail.refetch()} />
        ) : null}
        <TaskIntegritySection projectId={projectId} taskId={task.id} />
        <TaskDependencySection
          taskId={task.id}
          edges={edges}
          dependsOn={d?.depends_on ?? NO_IDS}
          tasks={tasks}
          onSelect={onSelect}
        />
        <TaskCostSection
          projectId={projectId}
          runId={task.run_id}
          taskId={task.id}
          since={run?.id === task.run_id ? run.created_at : task.started_at}
        />
        <TaskDiffSection projectId={projectId} taskId={task.id} status={task.status} />
        <TaskArtifactsSection projectId={projectId} taskId={task.id} status={task.status} />
        <SkipTaskSection
          projectId={projectId}
          taskId={task.id}
          status={task.status}
          mandatory={task.is_mandatory}
          myRole={project.data?.my_role ?? null}
        />
        {stopped && managed ? (
          <p role="note" className="rounded-md border border-border bg-muted/40 p-3 text-sm">
            {PLATFORM_MANAGED_NOTE}
          </p>
        ) : null}
        {canRetry ? (
          <form
            className="space-y-2 rounded-md border border-border p-3"
            onSubmit={(event) => {
              event.preventDefault();
              retry.mutation.mutate(
                { taskId: task.id, note: note.trim() ? note.trim() : null },
                {
                  onSuccess: () => {
                    toast.ok(
                      "Retry requested",
                      blocked?.upstream
                        ? `${blocked.upstream} gets one more attempt; this task starts after it.`
                        : "The task gets one more attempt.",
                    );
                    setNote("");
                  },
                  onError: (error) => {
                    toast.error("Could not retry the task", error);
                    void detail.refetch(); // the status shown may be out of date
                  },
                },
              );
            }}
          >
            <label className="block space-y-1">
              <span className="font-medium">Note for the agent (optional)</span>
              <textarea
                value={note}
                maxLength={2000}
                onChange={(e) => {
                  setNote(e.target.value);
                }}
                className="min-h-16 w-full rounded-md border border-border bg-background px-3 py-2 text-sm"
              />
            </label>
            <Button
              type="submit"
              size="sm"
              disabled={retry.mutation.isPending || retry.available === "missing"}
            >
              <RotateCcw aria-hidden="true" className="size-4" />{" "}
              {blocked?.upstream ? `Retry ${blocked.upstream}` : "Retry task"}
            </Button>
          </form>
        ) : null}
        <Link
          to={projectUrl(projectId, "office")}
          onClick={() => {
            select(task.role);
          }}
          className="inline-block text-accent hover:underline"
        >
          Show {roleInfo(task.role).name} in the office
        </Link>
      </div>
    </aside>
  );
}
