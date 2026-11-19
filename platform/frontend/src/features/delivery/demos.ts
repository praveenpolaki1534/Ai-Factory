/**
 * Phase demos (`aifp/api/v1/demos.py`): a release's user stories walked through in a browser by
 * their end-to-end tests and recorded, one clip per story with each acceptance criterion as a
 * caption. A release's build records its demo at its final checkpoint; a person can record it
 * again on the current code with a `test` run of the `e2e` suite.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import type { Run } from "@/api/contract";
import { api, call, type Schemas } from "@/api/http";
import { newIdempotencyKey, projectPath, request } from "@/api/request";

export type Demo = Schemas["DemoOut"];
export type DemoClip = Schemas["DemoClipOut"];
export type DemoStep = Schemas["DemoStepOut"];

export const DEMO_OPS = {
  list: "GET /api/v1/projects/{project_id}/demos",
  record: "POST /api/v1/projects/{project_id}/tests/run",
} as const satisfies Record<string, Operation>;

export const demoKeys = {
  list: (projectId: string) => ["project", projectId, "demos"] as const,
};

/** While a run may be recording, look for its demo this often. */
export const RECORDING_POLL_MS = 20_000;

export function useDemos(projectId: string, recording: boolean) {
  const available = useEndpoint(DEMO_OPS.list);
  const query = useQuery({
    queryKey: demoKeys.list(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/demos", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: recording ? RECORDING_POLL_MS : false,
  });
  return { available, query };
}

/** Record the demo again on the project's current code: a `test` run of the `e2e` suite. */
export function useRecordDemo(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint(DEMO_OPS.record);
  return {
    available,
    mutation: useMutation({
      mutationFn: () =>
        request<Run>("POST", projectPath(projectId, "/tests/run"), {
          idempotencyKey: newIdempotencyKey(),
          body: { suites: ["e2e"], ref: "head" },
        }),
      onSettled: () => client.invalidateQueries({ queryKey: demoKeys.list(projectId) }),
    }),
  };
}

/** Where a step starts in its clip: the title card and the pacing are before it. */
export function stepSeconds(step: DemoStep): number {
  return Math.max(0, step.at_ms / 1000);
}

export function demoTitle(demo: Demo): string {
  if (demo.release === 1) return "Phase 1 (MVP)";
  if (demo.release !== null) return `Phase ${String(demo.release)}`;
  return "Recorded on request";
}
