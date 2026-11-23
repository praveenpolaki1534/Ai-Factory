import { useQuery } from "@tanstack/react-query";
import { AlertTriangle } from "lucide-react";

import { canTry, useEndpoint } from "@/api/capabilities";
import type { PlanEdge, Task } from "@/api/contract";
import { projectPath, request } from "@/api/request";
import { WaitingOnBackend } from "@/components/EndpointGate";
import type { UsageReport } from "@/features/analytics/queries";
import { neighbours } from "@/features/tasks/neighbours";
import { location, useFindings } from "@/features/testing/findings";
import { formatCount } from "@/lib/format";
import { formatUsd } from "@/lib/money";

/**
 * The usage ledger of one run grouped by task. The report covers the last 30 days unless it is
 * given a first day, so it is asked from the day the run began (`since`, an ISO timestamp).
 */
function useTaskUsage(projectId: string, runId: string, since: string | null) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/usage");
  const from = since ? since.slice(0, 10) : null;
  const query = useQuery({
    queryKey: ["project", projectId, "usage", "task", runId, from] as const,
    queryFn: ({ signal }) =>
      request<UsageReport>("GET", projectPath(projectId, "/usage"), {
        query: { group_by: "task", run_id: runId, from },
        signal,
      }),
    enabled: canTry(available) && projectId !== "" && runId !== "",
    staleTime: 30_000,
  });
  return { available, data: query.data };
}

/**
 * What one task cost: the usage ledger grouped by task (`GET /usage?group_by=task`) for the
 * task's run. A task that made no model call (a starter-kit task, a skipped one) has no row.
 */
export function TaskCostSection({
  projectId,
  runId,
  taskId,
  since,
}: {
  projectId: string;
  runId: string;
  taskId: string;
  /** When the task's run began; the report starts on that day. */
  since: string | null;
}) {
  const usage = useTaskUsage(projectId, runId, since);
  if (usage.available === "missing") {
    return (
      <section aria-label="Task cost">
        <h3 className="mb-1 font-medium">Cost</h3>
        <WaitingOnBackend
          compact
          operation="GET /api/v1/projects/{project_id}/usage"
          feature="Cost per task"
          phase="P4"
        />
      </section>
    );
  }
  // A failed read says nothing about the task; the panel's other sections still stand.
  if (!usage.data) return null;
  const group = usage.data.groups.find((g) => g.key === taskId);
  return (
    <section aria-label="Task cost">
      <h3 className="mb-1 font-medium">Cost</h3>
      {group ? (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
          <dt className="text-muted-foreground">Spent</dt>
          <dd className="tabular">
            {formatUsd(group.cost_usd)}
            {Number(group.failed_cost_usd) > 0 ? (
              <span className="text-muted-foreground">
                {" "}
                ({formatUsd(group.failed_cost_usd)} on failed calls)
              </span>
            ) : null}
          </dd>
          <dt className="text-muted-foreground">Tokens</dt>
          <dd className="tabular">
            {formatCount(group.input_tokens)} in · {formatCount(group.output_tokens)} out
          </dd>
          {group.cache_read_input_tokens > 0 ? (
            <>
              <dt className="text-muted-foreground">Read from cache</dt>
              <dd className="tabular">{formatCount(group.cache_read_input_tokens)}</dd>
            </>
          ) : null}
          <dt className="text-muted-foreground">Model calls</dt>
          <dd className="tabular">
            {formatCount(group.calls)}
            {group.failed_calls > 0 ? ` (${formatCount(group.failed_calls)} failed)` : ""}
          </dd>
        </dl>
      ) : (
        <p className="text-muted-foreground">No model call is recorded for this task.</p>
      )}
    </section>
  );
}

function TaskNames({
  label,
  ids,
  tasks,
  onSelect,
}: {
  label: string;
  ids: string[];
  tasks: Record<string, Task>;
  onSelect: (id: string) => void;
}) {
  if (ids.length === 0) return null;
  return (
    <div>
      <p className="text-muted-foreground">
        {label} ({ids.length})
      </p>
      <ul aria-label={label} className="mt-0.5 space-y-0.5">
        {ids.map((id) => {
          const task = tasks[id];
          return (
            <li key={id} className="min-w-0">
              {task ? (
                <button
                  type="button"
                  title={`${task.title} (${task.key})`}
                  onClick={() => {
                    onSelect(id);
                  }}
                  className="block max-w-full truncate text-left text-accent hover:underline"
                >
                  {task.title}
                </button>
              ) : (
                // A task of another run, or one the event stream has not delivered yet.
                <span className="font-mono text-xs break-all text-muted-foreground">{id}</span>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** The tasks this one depends on and the tasks that depend on it, by name. */
export function TaskDependencySection({
  taskId,
  edges,
  dependsOn,
  tasks,
  onSelect,
}: {
  taskId: string;
  edges: readonly PlanEdge[];
  /** `depends_on` of the task's detail, used until the plan's edges are there. */
  dependsOn: string[];
  tasks: Record<string, Task>;
  onSelect: (id: string) => void;
}) {
  const { upstream, downstream } = neighbours(taskId, edges, dependsOn);
  return (
    <section aria-label="Task dependencies">
      <h3 className="mb-1 font-medium">Dependencies</h3>
      {upstream.length === 0 && downstream.length === 0 ? (
        <p className="text-muted-foreground">
          This task waits for no other task, and none waits for it.
        </p>
      ) : (
        <div className="space-y-2">
          <TaskNames label="Depends on" ids={upstream} tasks={tasks} onSelect={onSelect} />
          <TaskNames label="Needed by" ids={downstream} tasks={tasks} onSelect={onSelect} />
        </div>
      )}
    </section>
  );
}

/**
 * The checks this task's diff weakened (a removed or skipped test, fewer assertions, a silenced
 * linter), kept in its report after the agent was asked once to restore them. Nothing is shown
 * for a task without such findings, or while the findings are not served.
 */
export function TaskIntegritySection({ projectId, taskId }: { projectId: string; taskId: string }) {
  const findings = useFindings(projectId, { source: "test_integrity", taskId });
  const items = findings.query.data?.items ?? [];
  if (items.length === 0) return null;
  return (
    <section
      aria-label="Weakened checks"
      className="space-y-2 rounded-md border border-warning-fill/50 bg-warning/10 p-3"
    >
      <h3 className="flex items-center gap-1.5 font-medium text-warning">
        <AlertTriangle aria-hidden="true" className="size-4 shrink-0" />
        This task weakened checks
      </h3>
      <ul className="space-y-1.5">
        {items.map((finding) => {
          const where = location(finding.file, finding.line);
          return (
            <li key={finding.id}>
              <p className="break-words">{finding.summary}</p>
              <p className="font-mono text-xs break-all text-muted-foreground">
                {finding.category ? finding.category.replace(/_/g, " ") : ""}
                {finding.category && where ? " · " : ""}
                {where}
              </p>
            </li>
          );
        })}
      </ul>
      <p className="text-xs text-muted-foreground">
        A test of a removed feature is rightly removed; check that these were meant.
      </p>
    </section>
  );
}
