import type { PlanEdge, Task } from "@/api/contract";
import { STAGES, stageOf } from "@/features/workflow/stages";

export const W = 210;
export const H = 54;
const GAP_X = 56;
const GAP_Y = 14;
const PAD = 16;

export const STATUS_FILL: Record<string, string> = {
  pending: "#94A3B8",
  ready: "#64748B",
  running: "#2563EB",
  waiting: "#F59E0B",
  retrying: "#F59E0B",
  completed: "#16A34A",
  failed: "#DC2626",
  blocked: "#DC2626",
  cancelled: "#94A3B8",
  skipped: "#CBD5E1",
};

export interface Placed {
  task: Task;
  x: number;
  y: number;
}

/** Layered layout: a task's column is the length of its longest dependency chain. */
export function layoutGraph(
  tasks: Task[],
  edges: readonly PlanEdge[],
): { nodes: Placed[]; width: number; height: number } {
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const upstream = new Map<string, string[]>();
  for (const e of edges) {
    if (!byId.has(e.from) || !byId.has(e.to)) continue;
    const list = upstream.get(e.to);
    if (list) list.push(e.from);
    else upstream.set(e.to, [e.from]);
  }
  const depth = new Map<string, number>();
  const visiting = new Set<string>();
  const depthOf = (id: string): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    if (visiting.has(id)) return 0; // cycle guard; the planner validates acyclicity
    visiting.add(id);
    const d = Math.max(-1, ...(upstream.get(id) ?? []).map(depthOf)) + 1;
    visiting.delete(id);
    depth.set(id, d);
    return d;
  };
  const stageIndex = (t: Task) => {
    const s = stageOf(t);
    return s ? STAGES.findIndex((x) => x.id === s) : STAGES.length;
  };
  const columns = new Map<number, Task[]>();
  for (const task of tasks) {
    const d = depthOf(task.id);
    const col = columns.get(d);
    if (col) col.push(task);
    else columns.set(d, [task]);
  }
  const nodes: Placed[] = [];
  let maxRows = 0;
  for (const [d, col] of columns) {
    col.sort((a, b) => stageIndex(a) - stageIndex(b) || a.key.localeCompare(b.key));
    maxRows = Math.max(maxRows, col.length);
    col.forEach((task, i) => {
      nodes.push({ task, x: PAD + d * (W + GAP_X), y: PAD + i * (H + GAP_Y) });
    });
  }
  const cols = columns.size;
  return {
    nodes,
    width: PAD * 2 + cols * W + Math.max(0, cols - 1) * GAP_X,
    height: PAD * 2 + maxRows * H + Math.max(0, maxRows - 1) * GAP_Y,
  };
}
