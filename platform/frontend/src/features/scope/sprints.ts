/**
 * Sprints of a phase (`aifp/api/v1/sprints.py`): the approved features of one release in the
 * order they are built, grouped by story points (S = 1, M = 2, L = 4) into sprints. Before the
 * release's build starts, a person can move a story to another sprint, change the points a sprint
 * holds, or plan everything again; during and after the build, each story shows the development
 * tasks that build it and each sprint its progress and checkpoint.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { type Operation, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import type { Tone } from "@/components/status";

export type SprintPlan = Schemas["SprintPlanOut"];
export type Sprint = Schemas["SprintOut"];
export type SprintStory = Schemas["SprintStoryOut"];
export type SprintTask = Schemas["SprintTaskOut"];

export const SPRINT_OPS = {
  get: "GET /api/v1/projects/{project_id}/scope/sprints",
  save: "POST /api/v1/projects/{project_id}/scope/{scope_id}/sprints",
} as const satisfies Record<string, Operation>;

export const sprintKeys = {
  plan: (projectId: string, release: number) =>
    ["project", projectId, "scope", "sprints", release] as const,
};

/** While the phase's build runs, its tasks move: read the plan again this often. */
export const BUILDING_POLL_MS = 10_000;
const ACTIVE_RUN = new Set(["queued", "running", "waiting_approval"]);

export function useSprintPlan(projectId: string, release: number) {
  const available = useEndpoint(SPRINT_OPS.get);
  const query = useQuery({
    queryKey: sprintKeys.plan(projectId, release),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/scope/sprints", {
          params: { path: { project_id: projectId }, query: { release } },
          signal,
        }),
      ),
    enabled: available !== "missing",
    refetchInterval: (q) =>
      ACTIVE_RUN.has(q.state.data?.run_status ?? "") ? BUILDING_POLL_MS : false,
  });
  return { available, query };
}

export interface SprintChange {
  scopeId: string;
  capacity?: number;
  moves?: { id: string; sprint_no: number | null }[];
  reset?: boolean;
}

export function useSaveSprints(projectId: string, release: number) {
  const client = useQueryClient();
  const available = useEndpoint(SPRINT_OPS.save);
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ scopeId, capacity, moves, reset }: SprintChange) =>
        call(
          api.POST("/api/v1/projects/{project_id}/scope/{scope_id}/sprints", {
            params: { path: { project_id: projectId, scope_id: scopeId } },
            body: {
              release,
              capacity: capacity ?? null,
              moves: moves ?? [],
              reset: reset ?? false,
            },
          }),
        ),
      onSuccess: (plan) => {
        client.setQueryData(sprintKeys.plan(projectId, release), plan);
      },
      onError: () => client.invalidateQueries({ queryKey: sprintKeys.plan(projectId, release) }),
    }),
  };
}

const TASK_TONE: Partial<Record<string, Tone>> = {
  completed: "ok",
  skipped: "idle",
  running: "busy",
  retrying: "warn",
  waiting: "warn",
  blocked: "warn",
  failed: "fail",
  cancelled: "fail",
};

export function taskTone(status: string): Tone {
  return TASK_TONE[status] ?? "idle";
}

export function taskLabel(status: string): string {
  return status === "completed" ? "Done" : status.charAt(0).toUpperCase() + status.slice(1);
}

/** A sprint's state, from its tasks and the checkpoint that validates it. */
export function sprintState(sprint: Sprint, building: boolean): { tone: Tone; label: string } {
  if (sprint.checkpoint === "passed") return { tone: "ok", label: "Done, validated" };
  if (sprint.checkpoint === "failed") return { tone: "fail", label: "Validation failed" };
  // It failed, then a later checkpoint passed on code that includes this sprint's.
  if (sprint.checkpoint === "superseded") return { tone: "ok", label: "Validated later" };
  if (sprint.checkpoint === "running") return { tone: "busy", label: "Validating" };
  if (sprint.checkpoint === "debugging") return { tone: "warn", label: "Fixing what failed" };
  if (sprint.total > 0 && sprint.done === sprint.total) return { tone: "ok", label: "Tasks done" };
  if (sprint.done > 0) return { tone: "busy", label: "In progress" };
  return building ? { tone: "idle", label: "Up next" } : { tone: "idle", label: "Planned" };
}

/** The sprints a story can move to: every sprint, plus a new one after the last. */
export function sprintChoices(plan: SprintPlan): number[] {
  const numbers = plan.sprints.map((s) => s.number);
  const last = numbers.length > 0 ? Math.max(...numbers) : 0;
  return [...numbers, Math.min(last + 1, MAX_SPRINTS)].filter((n, i, all) => all.indexOf(n) === i);
}

export const MAX_SPRINTS = 20;
export const MIN_CAPACITY = 2;
export const MAX_CAPACITY = 40;

export function sprintTotals(plan: SprintPlan): { stories: number; points: number } {
  return plan.sprints.reduce(
    (acc, s) => ({ stories: acc.stories + s.stories.length, points: acc.points + s.points }),
    { stories: 0, points: 0 },
  );
}
