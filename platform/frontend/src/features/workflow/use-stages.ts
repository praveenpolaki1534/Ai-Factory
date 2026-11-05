import { useMemo } from "react";

import type { PlanEdge } from "@/api/contract";
import { useExecution } from "@/features/execution/store";
import { deriveStages, type StageView } from "@/features/workflow/stages";

/** The twelve stages of the current run, recomputed when tasks, commits or the run change. */
export function useStages(edges: readonly PlanEdge[]): StageView[] {
  const tasks = useExecution((s) => s.tasks);
  const files = useExecution((s) => s.files);
  const run = useExecution((s) => s.run);
  return useMemo(
    () => deriveStages(Object.values(tasks), edges, files, run),
    [tasks, edges, files, run],
  );
}
