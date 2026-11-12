import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

import type { Revisions } from "@/features/execution/model";
import { useExecutionStore } from "@/features/execution/store";

/**
 * Refetch the queries under `queryKey` whenever an event bumps `area` (see `Revisions`). REST
 * views stay current from the project's single event stream instead of polling.
 */
export function useRefreshOn(area: keyof Revisions, queryKey: readonly unknown[]) {
  const store = useExecutionStore();
  const client = useQueryClient();
  const key = useRef(queryKey);
  useEffect(() => {
    key.current = queryKey;
  });
  useEffect(() => {
    if (!store) return undefined;
    return store.subscribe((state, previous) => {
      if (state.revisions[area] !== previous.revisions[area]) {
        void client.invalidateQueries({ queryKey: key.current });
      }
    });
  }, [store, client, area]);
}
