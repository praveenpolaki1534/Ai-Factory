import type { PlanEdge, Task } from "@/api/contract";
import type { ExecutionState } from "@/features/execution/model";
import type { RolePair } from "@/features/office/scene/CollaborationPaths";

const HANDOFF_TARGET = new Set(["running", "ready"]);
const MAX_PAIRS = 10;

/**
 * Which robots to connect: a completed upstream task (plan DAG edge) feeding a task that is ready
 * or running now, plus agents that sent a change request to the orchestrator. Pure and real-data
 * only: no edge, no line.
 */
export function collaborationPairs(
  tasks: Record<string, Task>,
  edges: readonly PlanEdge[],
  executions: ExecutionState["executions"],
): RolePair[] {
  const seen = new Set<string>();
  const pairs: RolePair[] = [];
  const add = (pair: RolePair) => {
    const key = `${pair.from}->${pair.to}`;
    if (pair.from === pair.to || seen.has(key) || pairs.length >= MAX_PAIRS) return;
    seen.add(key);
    pairs.push(pair);
  };
  for (const exec of Object.values(executions)) {
    if (exec.completedAt === null && exec.lastMessage?.kind === "request_change") {
      add({ from: exec.role, to: "orchestrator", kind: "request" });
    }
  }
  for (const edge of edges) {
    const upstream = tasks[edge.from];
    const downstream = tasks[edge.to];
    if (!upstream || !downstream) continue;
    if (upstream.status === "completed" && HANDOFF_TARGET.has(downstream.status)) {
      add({ from: upstream.role, to: downstream.role, kind: "handoff" });
    }
  }
  return pairs;
}
