/** Runs, tasks, agents and run controls (13 §2.9–§2.12). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type {
  AgentRow,
  Plan,
  Run,
  RunEstimate,
  RunList,
  TaskDetail,
  TaskList,
} from "@/api/contract";
import { api, call } from "@/api/http";
import { newIdempotencyKey, projectPath, request, seg } from "@/api/request";
import { canTry, useEndpoint } from "@/api/capabilities";
import { isEstimate } from "@/features/execution/estimate";
import type { Usage } from "@/features/execution/model";
import type { ModernizeOperation } from "@/features/projects/creation/stacks";

const TERMINAL: ReadonlySet<string> = new Set(["completed", "failed", "cancelled"]);

export function isTerminalRun(run: Pick<Run, "status"> | null | undefined): boolean {
  return run ? TERMINAL.has(run.status) : true;
}

export const executionKeys = {
  runs: (projectId: string) => ["project", projectId, "runs"] as const,
  tasks: (projectId: string, runId: string | null) =>
    ["project", projectId, "tasks", runId] as const,
  task: (projectId: string, taskId: string) => ["project", projectId, "task", taskId] as const,
  plan: (projectId: string, runId: string) => ["project", projectId, "plan", runId] as const,
  agents: (projectId: string, runId: string | null) =>
    ["project", projectId, "agents", runId] as const,
  executions: (projectId: string, role: string, runId: string | null) =>
    ["project", projectId, "agent-executions", role, runId] as const,
  roleUsage: (projectId: string, runId: string | null) =>
    ["project", projectId, "role-usage", runId] as const,
};

/** The active run, else the most recent one (same rule as GET /tasks without run_id). */
export function pickRun(runs: Run[]): Run | null {
  return runs.find((r) => !isTerminalRun(r)) ?? runs[0] ?? null;
}

export function useRuns(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/runs");
  return useQuery({
    queryKey: executionKeys.runs(projectId),
    queryFn: ({ signal }) =>
      request<RunList>("GET", projectPath(projectId, "/runs"), { query: { limit: 20 }, signal }),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: (query) =>
      pickRun(query.state.data?.items ?? []) &&
      !isTerminalRun(pickRun(query.state.data?.items ?? []))
        ? 20_000
        : false,
  });
}

export function useTasks(projectId: string, runId: string | null) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/tasks");
  return useQuery({
    queryKey: executionKeys.tasks(projectId, runId),
    queryFn: ({ signal }) =>
      request<TaskList>("GET", projectPath(projectId, "/tasks"), {
        query: { run_id: runId },
        signal,
      }),
    enabled: canTry(available) && runId !== null,
  });
}

export function useTaskDetail(projectId: string, taskId: string | null) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/tasks/{task_id}");
  return useQuery({
    queryKey: executionKeys.task(projectId, taskId ?? ""),
    queryFn: ({ signal }) =>
      request<TaskDetail>("GET", projectPath(projectId, `/tasks/${seg(taskId ?? "")}`), { signal }),
    enabled: canTry(available) && taskId !== null && projectId !== "",
  });
}

export function usePlan(projectId: string, runId: string | null) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/runs/{run_id}/plan");
  return {
    available,
    query: useQuery({
      queryKey: executionKeys.plan(projectId, runId ?? ""),
      queryFn: ({ signal }) =>
        request<Plan>("GET", projectPath(projectId, `/runs/${seg(runId ?? "")}/plan`), { signal }),
      enabled: canTry(available) && runId !== null && projectId !== "",
    }),
  };
}

export function useAgentRows(projectId: string, runId: string | null) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/agents");
  return {
    available,
    query: useQuery({
      queryKey: executionKeys.agents(projectId, runId),
      queryFn: ({ signal }) =>
        request<{ run_id: string | null; items: AgentRow[] }>(
          "GET",
          projectPath(projectId, "/agents"),
          {
            query: { run_id: runId },
            signal,
          },
        ),
      enabled: available === "available" && projectId !== "",
    }),
  };
}

/** Token and cost totals per agent role from the usage ledger (`group_by=agent_role`). */
export function useRoleUsage(projectId: string, runId: string | null, live: boolean) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/usage");
  return useQuery({
    queryKey: executionKeys.roleUsage(projectId, runId),
    queryFn: async ({ signal }) => {
      const report = await call(
        api.GET("/api/v1/projects/{project_id}/usage", {
          params: {
            path: { project_id: projectId },
            query: { group_by: "agent_role", ...(runId ? { run_id: runId } : {}) },
          },
          signal,
        }),
      );
      const usage: Record<string, Usage> = {};
      for (const group of report.groups) {
        // Calls without a role (platform utility calls) are attributed to the orchestrator (04 §4.1).
        const key = group.key ?? "";
        usage[key === "" ? "orchestrator" : key] = {
          input: group.input_tokens,
          output: group.output_tokens,
          cacheRead: group.cache_read_input_tokens,
          cacheWrite: group.cache_write_input_tokens,
          costUsd: Number(group.cost_usd),
          calls: group.calls,
        };
      }
      return usage;
    },
    enabled: canTry(available) && projectId !== "",
    refetchInterval: live ? 15_000 : false,
  });
}

// ---------------------------------------------------------------- controls

function useInvalidateExecution(projectId: string) {
  const client = useQueryClient();
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: executionKeys.runs(projectId) }),
      client.invalidateQueries({ queryKey: ["project", projectId, "tasks"] }),
      client.invalidateQueries({ queryKey: ["project", projectId], exact: true }),
    ]);
}

/** What to start: the whole build, only the plan, or only the requirements analysis (13 §2.9). */
/** `feature` adds to an existing, validated codebase; `modernize` improves it (13 §2.17). */
export type StartMode = "build" | "plan" | "analyze" | "feature" | "modernize";

export interface StartOptions {
  mode?: StartMode;
  /** Build from this completed plan run instead of planning again. */
  planRunId?: string | null;
  /** Feature runs: what must still hold after the change. */
  constraints?: string[];
  /** Modernize runs: what to improve (13 §2.17, enum modernize_operation). */
  operations?: ModernizeOperation[];
  prompt?: string | null;
  documentIds?: string[] | null;
  maxParallelTasks?: number;
  skipPlanApproval?: boolean;
  budgetUsd?: string | null;
  /** Build this release of the approved product scope; release 1 is the MVP. */
  release?: number;
}

/** Whether the project's code came from an imported repository (13 §2.8): such a project can be
 * modernized before any run has built it. */
export function useHasImportedCode(projectId: string): boolean {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/sources");
  const query = useQuery({
    queryKey: ["project", projectId, "sources"],
    queryFn: ({ signal }) =>
      request<{ items: { status: string }[] }>("GET", projectPath(projectId, "/sources"), {
        signal,
      }),
    enabled: canTry(available) && projectId !== "",
    staleTime: 60_000,
  });
  return (query.data?.items ?? []).some((s) => s.status === "imported");
}

/** "Start Factory": POST /execute runs analyze → plan → build end to end (13 §2.9). */
export function useStartRun(projectId: string) {
  const invalidate = useInvalidateExecution(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/execute");
  const plan = useEndpoint("POST /api/v1/projects/{project_id}/plan");
  const analyze = useEndpoint("POST /api/v1/projects/{project_id}/analyze");
  const feature = useEndpoint("POST /api/v1/projects/{project_id}/features");
  const modernize = useEndpoint("POST /api/v1/projects/{project_id}/modernize");
  return {
    available,
    /** Whether the separate plan, analyze, feature and modernize starts are served. */
    stages: {
      plan: canTry(plan),
      analyze: canTry(analyze),
      feature: canTry(feature),
      modernize: canTry(modernize),
    },
    mutation: useMutation({
      mutationFn: (options: StartOptions) => {
        const mode = options.mode ?? "build";
        if (mode === "modernize") {
          return request<Run>("POST", projectPath(projectId, "/modernize"), {
            idempotencyKey: newIdempotencyKey(),
            body: {
              operations: options.operations ?? [],
              notes: options.prompt ?? null,
              document_ids: options.documentIds ?? null,
            },
          });
        }
        if (mode === "feature") {
          return request<Run>("POST", projectPath(projectId, "/features"), {
            idempotencyKey: newIdempotencyKey(),
            body: {
              description: options.prompt ?? "",
              document_ids: options.documentIds ?? null,
              constraints: options.constraints ?? [],
              // The existing unit tests run again at the final checkpoint.
              regression: { suites: ["unit"] },
            },
          });
        }
        if (mode !== "build") {
          return request<Run>(
            "POST",
            projectPath(projectId, mode === "plan" ? "/plan" : "/analyze"),
            {
              idempotencyKey: newIdempotencyKey(),
              body: { prompt: options.prompt ?? null, document_ids: options.documentIds ?? null },
            },
          );
        }
        return request<Run>("POST", projectPath(projectId, "/execute"), {
          idempotencyKey: newIdempotencyKey(),
          body: {
            plan_run_id: options.planRunId ?? null,
            prompt: options.prompt ?? null,
            document_ids: options.documentIds ?? null,
            options: {
              skip_plan_approval: options.skipPlanApproval ?? false,
              // Unless a person chose, the server's AIFP_RUN_MAX_PARALLEL_TASKS applies.
              ...(options.maxParallelTasks === undefined
                ? {}
                : { max_parallel_tasks: options.maxParallelTasks }),
              ...(options.release === undefined ? {} : { release: options.release }),
            },
            budget_usd: options.budgetUsd ?? null,
          },
        });
      },
      onSettled: invalidate,
    }),
  };
}

export function usePauseRun(projectId: string) {
  const invalidate = useInvalidateExecution(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/runs/{run_id}/pause");
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ runId, mode }: { runId: string; mode: "soft" | "now" }) =>
        request<Run>("POST", projectPath(projectId, `/runs/${seg(runId)}/pause`), {
          body: { mode },
        }),
      onSettled: invalidate,
    }),
  };
}

export function useResumeRun(projectId: string) {
  const invalidate = useInvalidateExecution(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/runs/{run_id}/resume");
  return {
    available,
    mutation: useMutation({
      mutationFn: (runId: string) =>
        request<Run>("POST", projectPath(projectId, `/runs/${seg(runId)}/resume`)),
      onSettled: invalidate,
    }),
  };
}

export function useCancelRun(projectId: string) {
  const invalidate = useInvalidateExecution(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/runs/{run_id}/cancel");
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ runId, reason }: { runId: string; reason: string | null }) =>
        request<Run>("POST", projectPath(projectId, `/runs/${seg(runId)}/cancel`), {
          body: { reason },
        }),
      onSettled: invalidate,
    }),
  };
}

export function useRetryTask(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint("POST /api/v1/projects/{project_id}/tasks/{task_id}/retry");
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ taskId, note }: { taskId: string; note: string | null }) =>
        request<TaskDetail>("POST", projectPath(projectId, `/tasks/${seg(taskId)}/retry`), {
          body: { note },
        }),
      onSettled: () => client.invalidateQueries({ queryKey: ["project", projectId, "tasks"] }),
    }),
  };
}

/** Editors and maintainers control runs (13 §2.10); viewers only watch. */
export function canControlRuns(role: string | null | undefined): boolean {
  return role === "editor" || role === "maintainer";
}

export interface ReadyPlan {
  runId: string;
  runNo: number;
  tasks: number | null;
  /** What the plan is expected to cost; null for plans made before estimates. */
  estimate: RunEstimate | null;
}

/**
 * The newest completed plan that no later build has used: Start can build from it without
 * planning again (`plan_run_id`).
 */
export function readyPlan(runs: readonly Run[]): ReadyPlan | null {
  // Newest first, as GET /runs returns them.
  for (const run of runs) {
    if (run.kind === "build") return null;
    if (run.kind === "plan" && run.status === "completed" && run.plan_version > 0) {
      return {
        runId: run.id,
        runNo: run.run_no,
        tasks: run.summary.tasks?.total ?? null,
        estimate: isEstimate(run.estimate) ? run.estimate : null,
      };
    }
  }
  return null;
}

export interface UnfinishedRun {
  runId: string;
  runNo: number;
  /** Tasks it completed and tasks it planned, when the orchestrator wrote the counts. */
  done: number | null;
  total: number | null;
}

/** Run kinds that build from a plan of tasks, so a stopped one can carry on (13 §2.10). */
const CONTINUABLE_KINDS: ReadonlySet<string> = new Set([
  "build",
  "feature",
  "modernize",
  "migrate",
]);

/**
 * The newest build, feature, modernize or migrate run that stopped (failed or cancelled) after it
 * had a plan. It can carry on with its plan, code and completed tasks, where a new run would plan
 * and build again. Later runs that never got a plan do not hide it; a later run that built
 * something does.
 */
export function unfinishedRun(runs: readonly Run[]): UnfinishedRun | null {
  // Newest first, as GET /runs returns them.
  for (const run of runs) {
    if (!CONTINUABLE_KINDS.has(run.kind)) continue;
    const stopped = run.status === "failed" || run.status === "cancelled";
    if (stopped && run.plan_version === 0) continue;
    if (!stopped) return null;
    return {
      runId: run.id,
      runNo: run.run_no,
      done: run.summary.tasks?.by_status?.completed ?? null,
      total: run.summary.tasks?.total ?? null,
    };
  }
  return null;
}
