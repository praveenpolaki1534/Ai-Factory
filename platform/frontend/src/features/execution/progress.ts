/**
 * What the run is doing, in plain language (`GET /runs/{id}/progress`, aifp.orchestrator.progress):
 * the stage ("Final check, fix round 1 of 5: REQ-0016 story failing"), the task counts and an
 * estimate of the time left. Refetched as the run moves: whenever the live task statuses change,
 * and every few seconds while the run is in a stage that moves on its own.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import type { Task } from "@/api/contract";
import type { components } from "@/api/schema.gen";
import { canTry, useEndpoint } from "@/api/capabilities";
import { projectPath, request, seg } from "@/api/request";
import { executionKeys } from "@/features/execution/queries";
import { formatDuration } from "@/lib/format";

export type RunProgress = components["schemas"]["RunProgressOut"];

export const PROGRESS_OPERATION = "GET /api/v1/projects/{project_id}/runs/{run_id}/progress";

/** Stages that move without a person: polled. The others change on a person's action. */
const MOVING: ReadonlySet<string> = new Set([
  "queued",
  "planning",
  "building",
  "checking",
  "fixing",
  "readiness",
]);
const POLL_MS = 10_000;

export function progressKey(projectId: string, runId: string | null) {
  return [...executionKeys.runs(projectId), runId, "progress"] as const;
}

export function useRunProgress(projectId: string, runId: string | null, signature: string) {
  const available = useEndpoint(PROGRESS_OPERATION);
  const client = useQueryClient();
  const query = useQuery({
    queryKey: progressKey(projectId, runId),
    queryFn: ({ signal }) =>
      request<RunProgress>("GET", projectPath(projectId, `/runs/${seg(runId ?? "")}/progress`), {
        signal,
      }),
    enabled: canTry(available) && runId !== null && projectId !== "",
    refetchInterval: (q) => (MOVING.has(q.state.data?.stage ?? "") ? POLL_MS : false),
  });
  // A task or the run changed in the live feed: what the run is doing may have changed too.
  const seen = useRef(signature);
  useEffect(() => {
    if (seen.current === signature) return;
    seen.current = signature;
    if (runId === null || projectId === "") return;
    void client.invalidateQueries({ queryKey: progressKey(projectId, runId) });
  }, [client, projectId, runId, signature]);
  return { available, query };
}

/** A short fingerprint of the live run: its status and phase and each task's status. */
export function liveSignature(
  run: { status: string; phase: string | null } | null,
  tasks: Readonly<Record<string, Pick<Task, "status">>>,
): string {
  const counts = new Map<string, number>();
  for (const task of Object.values(tasks)) {
    counts.set(task.status, (counts.get(task.status) ?? 0) + 1);
  }
  const parts = [...counts.entries()].sort(([a], [b]) => a.localeCompare(b));
  return [run?.status ?? "", run?.phase ?? "", ...parts.map(([s, n]) => `${s}:${String(n)}`)].join(
    "|",
  );
}

/** "12 done · 2 running · 9 left" (and the stopped ones, when there are any). */
export function countsText(tasks: RunProgress["tasks"]): string {
  const parts = [
    `${String(tasks.done)} done`,
    `${String(tasks.running)} running`,
    `${String(tasks.left)} left`,
  ];
  if (tasks.stopped > 0) parts.push(`${String(tasks.stopped)} stopped`);
  return parts.join(" · ");
}

/** "About 25m 00s left (estimate)", or null without one. */
export function timeLeftText(progress: Pick<RunProgress, "time_left">): string | null {
  const left = progress.time_left;
  if (!left) return null;
  if (left.seconds < 60) return "Less than a minute of tasks left (estimate)";
  return `About ${formatDuration(left.seconds)} left (estimate)`;
}

/** Where a person's retry would race the platform: it manages its checkpoint's fixes. */
export function isPlatformManaged(task: Pick<Task, "inserted_cause">): boolean {
  return task.inserted_cause === "debug";
}

export const PLATFORM_MANAGED_NOTE =
  "The platform manages this fix: the check runs again and starts a new round by itself.";
