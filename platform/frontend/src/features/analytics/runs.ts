import { useRuns } from "@/features/execution/queries";
import { humanize } from "@/features/execution/roles";

export interface RunOption {
  id: string;
  label: string;
}

/** Runs of a project for filter selects ("Run #3, build, completed"); empty while unavailable. */
export function usePlainRunOptions(projectId: string): { options: RunOption[] } {
  const runs = useRuns(projectId);
  const options = (runs.data?.items ?? []).map((run) => ({
    id: run.id,
    label: `Run #${String(run.run_no)}, ${humanize(run.kind).toLowerCase()}, ${humanize(run.status).toLowerCase()}`,
  }));
  return { options };
}
