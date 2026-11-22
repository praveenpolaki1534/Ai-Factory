import type { PlanEdge } from "@/api/contract";

/** The ids on the other end of a task's plan edges: what it waits for, and what waits for it. */
export function neighbours(taskId: string, edges: readonly PlanEdge[], fallbackUpstream: string[]) {
  const upstream = new Set<string>();
  const downstream = new Set<string>();
  for (const edge of edges) {
    if (edge.to === taskId) upstream.add(edge.from);
    if (edge.from === taskId) downstream.add(edge.to);
  }
  // Without the plan (not served, still loading) the task's own detail names what it waits for.
  if (upstream.size === 0) for (const id of fallbackUpstream) upstream.add(id);
  return { upstream: [...upstream], downstream: [...downstream] };
}
