import { useMemo } from "react";

import { type StationId, type StationState, stationStates } from "@/features/workflow/stations";
import { useStages } from "@/features/workflow/use-stages";

const NO_EDGES: never[] = [];

/** Station states for the open project's current run (needs an ExecutionProvider). */
export function useStationStates(): Record<StationId, StationState> {
  const stages = useStages(NO_EDGES);
  return useMemo(() => stationStates(stages), [stages]);
}
