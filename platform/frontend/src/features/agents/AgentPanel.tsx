import { ExternalLink, RotateCcw, X } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router";

import type { Task } from "@/api/contract";
import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { tabPanelId } from "@/components/ui/tab-ids";
import { Tabs } from "@/components/ui/tabs";
import { RobotAvatar } from "@/features/agents/RobotAvatar";
import type { AgentView, ExecutionInfo } from "@/features/execution/model";
import {
  canControlRuns,
  useAgentExecutions,
  useRetryTask,
  useTaskDetail,
} from "@/features/execution/queries";
import { departmentName, roleInfo, tierLabel } from "@/features/execution/roles";
import { useAgent, useExecution } from "@/features/execution/store";
import { STATE_LOOK } from "@/features/office/robot-state";
import { taskStatusTone } from "@/features/projects/project-status";
import { useProject } from "@/features/projects/queries";
import {
  formatCount,
  formatDuration,
  formatRelative,
  formatTime,
  formatUsdNumber,
  secondsBetween,
} from "@/lib/format";
import { cn } from "@/lib/utils";

type TabId = "overview" | "task" | "activity" | "files" | "logs" | "usage";

const TABS: { id: TabId; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "task", label: "Current task" },
  { id: "activity", label: "Activity" },
  { id: "files", label: "Files" },
  { id: "logs", label: "Logs" },
  { id: "usage", label: "Tokens" },
];

const PREFIX = "agent-panel";

/** Everything known about one agent, from tasks, agent events and the usage ledger. */
export function AgentPanel({
  role,
  onClose,
  className,
}: {
  role: string;
  onClose: () => void;
  className?: string;
}) {
  const view = useAgent(role);
  const [tab, setTab] = useState<TabId>("overview");
  const info = roleInfo(role);
  if (!view) return null;
  const look = STATE_LOOK[view.robot];
  return (
    <aside
      aria-label={`${info.name} details`}
      className={cn("flex min-h-0 flex-col bg-card", className)}
    >
      <header className="flex items-start gap-3 border-b border-border px-4 py-3">
        <RobotAvatar role={role} state={view.robot} size={44} />
        <div className="min-w-0 flex-1">
          <h2 className="truncate font-semibold">{info.name}</h2>
          <p className="text-xs text-muted-foreground">{departmentName(info.department)}</p>
          <div className="mt-1">
            <StatusBadge tone={look.tone} label={view.label} />
          </div>
        </div>
        <button
          type="button"
          aria-label="Close agent details"
          onClick={onClose}
          className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <X aria-hidden="true" className="size-4" />
        </button>
      </header>
      <Tabs
        items={TABS}
        value={tab}
        onChange={setTab}
        label="Agent details"
        idPrefix={PREFIX}
        className="gap-0 px-1 [&>button]:px-2.5"
      />
      <div
        id={tabPanelId(PREFIX, tab)}
        role="tabpanel"
        className="min-h-0 flex-1 overflow-y-auto p-4"
      >
        {tab === "overview" ? <OverviewTab view={view} /> : null}
        {tab === "task" ? <TaskTab view={view} /> : null}
        {tab === "activity" ? <ActivityTab role={role} /> : null}
        {tab === "files" ? <FilesTab view={view} /> : null}
        {tab === "logs" ? <LogsTab role={role} /> : null}
        {tab === "usage" ? <UsageTab view={view} /> : null}
      </div>
    </aside>
  );
}

function useCurrentTask(view: AgentView): Task | null {
  return useExecution((s) => (view.taskId ? (s.tasks[view.taskId] ?? null) : null));
}

function useExecutionInfo(view: AgentView): ExecutionInfo | null {
  return useExecution((s) => (view.executionId ? (s.executions[view.executionId] ?? null) : null));
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  );
}

function OverviewTab({ view }: { view: AgentView }) {
  const info = roleInfo(view.role);
  const task = useCurrentTask(view);
  const exec = useExecutionInfo(view);
  const usage = useExecution((s) => s.roleUsage[view.role]);
  const tasks = useExecution((s) => s.tasks);
  const historyList = useMemo(
    () =>
      Object.values(tasks)
        .filter((t) => t.role === view.role && t.id !== view.taskId)
        .sort((a, b) =>
          (b.completed_at ?? b.started_at ?? "").localeCompare(
            a.completed_at ?? a.started_at ?? "",
          ),
        )
        .slice(0, 8),
    [tasks, view.role, view.taskId],
  );
  const pct = view.progress === null ? null : Math.round(view.progress * 100);
  return (
    <div className="space-y-5 text-sm">
      <p className="text-muted-foreground">{info.description}</p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
        <Row label="Current task">{task?.title ?? "None"}</Row>
        <Row label="Progress">
          {pct === null ? (
            "No tasks in this run"
          ) : (
            <span className="flex items-center gap-2">
              <span className="h-1.5 w-24 overflow-hidden rounded-full bg-muted">
                <span
                  className="block h-full rounded-full bg-accent"
                  style={{ width: `${String(pct)}%` }}
                />
              </span>
              <span className="tabular">
                {view.totals.completed} of {view.totals.total} tasks
              </span>
            </span>
          )}
        </Row>
        <Row label="Model">
          {exec?.model ? (
            <>
              {exec.model}
              <span className="text-muted-foreground">
                {" "}
                ({exec.provider ?? "provider not reported"}, {tierLabel(exec.tier)})
              </span>
            </>
          ) : (
            <span className="text-muted-foreground">
              Default tier {tierLabel(info.defaultTier)}, no call yet
            </span>
          )}
        </Row>
        <Row label="Duration">
          {task?.started_at
            ? formatDuration(secondsBetween(task.started_at, task.completed_at))
            : "–"}
        </Row>
        <Row label="Attempts">
          {task ? `${String(task.attempt_count)} of ${String(task.max_attempts)}` : "–"}
          {task && task.attempt_count > 1 ? (
            <span className="text-warning"> ({task.attempt_count - 1} retried)</span>
          ) : null}
        </Row>
        <Row label="Current file">
          {view.file ? <code className="font-mono text-xs">{view.file}</code> : "–"}
        </Row>
        <Row label="Latest message">{exec?.lastMessage?.preview ?? "–"}</Row>
        <Row label="Latest action">
          {exec?.lastTool ? (
            <code className="font-mono text-xs">{exec.lastTool.summary}</code>
          ) : (
            "–"
          )}
        </Row>
        <Row label="Tokens">
          {usage
            ? `${formatCount(usage.input + usage.output + usage.cacheRead + usage.cacheWrite)} (${formatUsdNumber(usage.costUsd)})`
            : "–"}
        </Row>
        {task?.blocked_reason ? <Row label="Blocked">{task.blocked_reason}</Row> : null}
      </dl>
      <section>
        <h3 className="mb-2 font-medium">Task history</h3>
        {historyList.length === 0 ? (
          <p className="text-muted-foreground">No other tasks for this agent in this run.</p>
        ) : (
          <ul className="divide-y divide-border rounded-md border border-border">
            {historyList.map((t) => {
              const tone = taskStatusTone(t.status);
              return (
                <li key={t.id} className="flex items-center justify-between gap-3 px-3 py-2">
                  <span className="min-w-0 truncate" title={t.title}>
                    {t.title}
                  </span>
                  <StatusBadge
                    tone={tone.tone === "busy" ? "idle" : tone.tone}
                    label={tone.label}
                  />
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}

function TaskTab({ view }: { view: AgentView }) {
  const projectId = useExecution((s) => s.projectId);
  const source = useExecution((s) => s.source);
  const task = useCurrentTask(view);
  const detail = useTaskDetail(
    source === "live" ? projectId : "",
    source === "live" ? view.taskId : null,
  );
  const project = useProject(projectId, source === "live");
  const retry = useRetryTask(projectId);
  if (!task)
    return (
      <EmptyState title="No current task">
        This agent has nothing assigned in the selected run.
      </EmptyState>
    );
  const tone = taskStatusTone(task.status);
  const canRetry =
    (task.status === "failed" || task.status === "blocked") &&
    canControlRuns(project.data?.my_role);
  const d = detail.data;
  return (
    <div className="space-y-4 text-sm">
      <div>
        <h3 className="font-medium">{task.title}</h3>
        <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <code className="font-mono">{task.key}</code>
          <StatusBadge tone={tone.tone} label={tone.label} />
          {task.task_type ? <span>{task.task_type.replace(/_/g, " ")}</span> : null}
        </p>
      </div>
      {canRetry ? (
        <Button
          size="sm"
          variant="outline"
          disabled={retry.mutation.isPending || retry.available === "missing"}
          onClick={() => {
            retry.mutation.mutate(
              { taskId: task.id, note: null },
              {
                onSuccess: () => {
                  toast.ok("Retry requested", "The task gets one more attempt.");
                },
                onError: (error) => {
                  toast.error("Could not retry the task", error);
                },
              },
            );
          }}
        >
          <RotateCcw aria-hidden="true" className="size-4" /> Retry task
        </Button>
      ) : null}
      {source === "demo" ? (
        <p className="text-muted-foreground">
          Task specifications are not part of the simulated replay.
        </p>
      ) : detail.isPending && view.taskId ? (
        <Skeleton className="h-32" />
      ) : detail.isError ? (
        <ProblemAlert error={detail.error} onRetry={() => void detail.refetch()} />
      ) : d ? (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
          <Row label="Owns">
            {d.owned_paths.length > 0 ? <PathList paths={d.owned_paths} /> : "–"}
          </Row>
          <Row label="Reads">
            {d.read_paths.length > 0 ? <PathList paths={d.read_paths} /> : "–"}
          </Row>
          <Row label="Gates">
            {d.gates.length > 0 ? d.gates.join(", ").replace(/_/g, " ") : "–"}
          </Row>
          <Row label="Requirements">
            {d.requirement_keys.length > 0 ? d.requirement_keys.join(", ") : "–"}
          </Row>
          <Row label="Depends on">
            {d.depends_on.length > 0
              ? `${String(d.depends_on.length)} task${d.depends_on.length === 1 ? "" : "s"}`
              : "None"}
          </Row>
          <Row label="Model hint">{tierLabel(d.tier_hint)}</Row>
          {d.last_error ? (
            <Row label="Last error">
              <span className="text-destructive">
                {d.last_error.message ?? d.last_error.code ?? "Error"}
              </span>
            </Row>
          ) : null}
        </dl>
      ) : null}
      {d && Object.keys(d.spec).length > 0 ? (
        <details className="rounded-md border border-border">
          <summary className="cursor-pointer px-3 py-2 font-medium">Task specification</summary>
          <pre className="ide-scroll max-h-64 overflow-auto bg-ide-bg p-3 font-mono text-xs text-ide-foreground">
            {JSON.stringify(d.spec, null, 2)}
          </pre>
        </details>
      ) : null}
      {source === "live" ? (
        <Link
          to={projectUrl(projectId, "tasks")}
          className="inline-flex items-center gap-1 text-accent hover:underline"
        >
          Open in Task Manager <ExternalLink aria-hidden="true" className="size-3.5" />
        </Link>
      ) : null}
    </div>
  );
}

function PathList({ paths }: { paths: string[] }) {
  return (
    <ul className="space-y-0.5">
      {paths.slice(0, 6).map((p) => (
        <li key={p} className="truncate font-mono text-xs" title={p}>
          {p}
        </li>
      ))}
      {paths.length > 6 ? (
        <li className="text-xs text-muted-foreground">and {paths.length - 6} more</li>
      ) : null}
    </ul>
  );
}

const EMPTY_ACTIVITY: never[] = [];

function ActivityTab({ role }: { role: string }) {
  const items = useExecution((s) => s.activity[role] ?? EMPTY_ACTIVITY);
  const list = useMemo(() => items.slice().reverse(), [items]);
  if (list.length === 0) {
    return (
      <EmptyState title="No activity yet">
        Tool calls, notes and status changes appear here as the agent works.
      </EmptyState>
    );
  }
  return (
    <ol className="space-y-2 text-sm" aria-label="Agent activity">
      {list.map((item) => (
        <li key={item.id} className="flex gap-3">
          <time
            dateTime={item.ts}
            className="tabular w-16 shrink-0 pt-0.5 text-xs text-muted-foreground"
          >
            {formatTime(item.ts)}
          </time>
          <span
            className={cn(
              "min-w-0 flex-1 break-words",
              item.kind === "tool" && "font-mono text-xs",
              item.tone === "fail" && "text-destructive",
            )}
          >
            {item.text}
          </span>
        </li>
      ))}
    </ol>
  );
}

function FilesTab({ view }: { view: AgentView }) {
  const projectId = useExecution((s) => s.projectId);
  const live = useExecution((s) => s.source === "live");
  const files = useExecution((s) => s.files);
  const task = useCurrentTask(view);
  const touched = useMemo(() => files.filter((f) => f.role === view.role), [files, view.role]);
  return (
    <div className="space-y-4 text-sm">
      <section>
        <h3 className="mb-2 font-medium">Changed by this agent</h3>
        {touched.length === 0 ? (
          <p className="text-muted-foreground">No file edits or commits reported yet.</p>
        ) : (
          <ul className="divide-y divide-border rounded-md border border-border">
            {touched.slice(0, 50).map((f) => (
              <li key={f.key} className="flex items-center justify-between gap-3 px-3 py-2">
                {live ? (
                  <Link
                    to={`${projectUrl(projectId, "files")}?path=${encodeURIComponent(f.path)}`}
                    className="min-w-0 truncate font-mono text-xs text-accent hover:underline"
                    title={f.path}
                  >
                    {f.path}
                  </Link>
                ) : (
                  <span className="min-w-0 truncate font-mono text-xs" title={f.path}>
                    {f.path}
                  </span>
                )}
                <span className="shrink-0 text-xs text-muted-foreground">
                  {f.kind === "commit" ? "Committed" : "Edited"} {formatRelative(f.ts)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
      {task && task.owned_paths.length > 0 ? (
        <section>
          <h3 className="mb-2 font-medium">Paths this task owns</h3>
          <PathList paths={task.owned_paths} />
        </section>
      ) : null}
    </div>
  );
}

const EMPTY_LOGS: never[] = [];

function LogsTab({ role }: { role: string }) {
  const projectId = useExecution((s) => s.projectId);
  const live = useExecution((s) => s.source === "live");
  const all = useExecution((s) => (s.logs.length > 0 ? s.logs : EMPTY_LOGS));
  const lines = useMemo(() => all.filter((l) => l.role === role).slice(-300), [all, role]);
  return (
    <div className="space-y-3 text-sm">
      {lines.length === 0 ? (
        <p className="text-muted-foreground">No log lines from this agent&apos;s sandboxes yet.</p>
      ) : (
        <pre
          aria-label="Agent log lines"
          className="ide-scroll max-h-96 overflow-auto rounded-md bg-ide-bg p-3 font-mono text-xs leading-5 text-ide-foreground"
        >
          {lines.map((l) => (
            <div key={l.key} className={cn(l.stream === "stderr" && "text-[#fca5a5]")}>
              {l.text}
            </div>
          ))}
        </pre>
      )}
      {live ? (
        <Link
          to={projectUrl(projectId, "logs")}
          className="inline-flex items-center gap-1 text-accent hover:underline"
        >
          Open Terminal & Logs <ExternalLink aria-hidden="true" className="size-3.5" />
        </Link>
      ) : null}
    </div>
  );
}

function UsageTab({ view }: { view: AgentView }) {
  const projectId = useExecution((s) => s.projectId);
  const source = useExecution((s) => s.source);
  const runId = useExecution((s) => s.run?.id ?? null);
  const usage = useExecution((s) => s.roleUsage[view.role]);
  const exec = useExecutionInfo(view);
  const executions = useAgentExecutions(source === "live" ? projectId : "", view.role, runId);
  return (
    <div className="space-y-5 text-sm">
      <section>
        <h3 className="mb-2 font-medium">This run, from the usage ledger</h3>
        {usage ? (
          <dl className="grid grid-cols-2 gap-3">
            <Metric label="Input tokens" value={formatCount(usage.input)} />
            <Metric label="Output tokens" value={formatCount(usage.output)} />
            <Metric label="Cached tokens read" value={formatCount(usage.cacheRead)} />
            <Metric label="Cache writes" value={formatCount(usage.cacheWrite)} />
            <Metric label="Model calls" value={formatCount(usage.calls)} />
            <Metric label="Estimated cost" value={formatUsdNumber(usage.costUsd)} />
          </dl>
        ) : (
          <p className="text-muted-foreground">
            No model calls recorded for this agent in this run.
          </p>
        )}
      </section>
      {exec ? (
        <section>
          <h3 className="mb-2 font-medium">Current attempt (live)</h3>
          <dl className="grid grid-cols-2 gap-3">
            <Metric label="Input" value={formatCount(exec.usage.input)} />
            <Metric label="Output" value={formatCount(exec.usage.output)} />
            <Metric label="Cache read" value={formatCount(exec.usage.cacheRead)} />
            <Metric label="Cost" value={formatUsdNumber(exec.usage.costUsd)} />
          </dl>
        </section>
      ) : null}
      <section>
        <h3 className="mb-2 font-medium">Attempts</h3>
        {source === "demo" ? (
          <p className="text-muted-foreground">
            Attempt history is not part of the simulated replay.
          </p>
        ) : executions.available === "missing" ? (
          <WaitingOnBackend
            compact
            operation="GET /api/v1/projects/{project_id}/agent-executions"
            feature="Attempt history"
            phase="P3"
          />
        ) : executions.query.data ? (
          executions.query.data.items.length === 0 ? (
            <p className="text-muted-foreground">No attempts yet.</p>
          ) : (
            <ul className="divide-y divide-border rounded-md border border-border">
              {executions.query.data.items.map((e) => (
                <li key={e.id} className="flex items-center justify-between gap-3 px-3 py-2">
                  <span>
                    Attempt {e.attempt_no} <span className="text-muted-foreground">{e.model}</span>
                  </span>
                  <span className="tabular text-xs text-muted-foreground">
                    {formatCount(e.usage.input_tokens + e.usage.output_tokens)} tokens
                  </span>
                </li>
              ))}
            </ul>
          )
        ) : null}
      </section>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-border px-3 py-2">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="tabular mt-0.5 font-semibold">{value}</dd>
    </div>
  );
}
