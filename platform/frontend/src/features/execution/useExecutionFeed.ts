/**
 * Keeps an execution store in sync with the backend: a REST snapshot (runs, tasks, usage by role)
 * plus the project's SSE stream (13 §3). Events are buffered and applied in small batches so a
 * backfill of hundreds of events is one state update, not hundreds.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { useStore } from "zustand";

import { EVENT_TYPES, type EventEnvelope, type Run } from "@/api/contract";
import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call } from "@/api/http";
import {
  executionKeys,
  isTerminalRun,
  pickRun,
  useRoleUsage,
  useRuns,
  useTasks,
} from "@/features/execution/queries";
import { executionActions, type ExecutionStore } from "@/features/execution/store";

const FLUSH_MS = 120;
const REFETCH_DEBOUNCE_MS = 750;

export function parseEnvelope(message: MessageEvent<string>): EventEnvelope | null {
  try {
    const raw = JSON.parse(message.data) as Partial<EventEnvelope>;
    if (typeof raw.type !== "string" || typeof raw.ts !== "string") return null;
    return {
      id: message.lastEventId || `${raw.ts}:${raw.type}`,
      type: raw.type,
      ts: raw.ts,
      project_id: typeof raw.project_id === "string" ? raw.project_id : "",
      run_id: typeof raw.run_id === "string" ? raw.run_id : null,
      task_id: typeof raw.task_id === "string" ? raw.task_id : null,
      data: raw.data && typeof raw.data === "object" ? raw.data : {},
    };
  } catch {
    return null;
  }
}

function resetReason(data: string): string | null {
  try {
    const parsed = JSON.parse(data) as { reason?: unknown };
    return typeof parsed.reason === "string" ? parsed.reason : null;
  } catch {
    return null;
  }
}

/** The viewed run if the person picked one (and it is listed), else the active or latest run. */
export function chooseRun(runs: Run[], viewRunId: string | null): Run | null {
  return (viewRunId ? runs.find((r) => r.id === viewRunId) : undefined) ?? pickRun(runs);
}

const TIMELINE_PAGES = 4; // 4 × 500 events, the client's timeline cap

/** A finished run's stored events (13 §2.10 timeline), replayed into the store when viewed. */
function useRunTimeline(projectId: string, runId: string | null) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/runs/{run_id}/timeline");
  return useQuery({
    queryKey: ["project", projectId, "run-timeline", runId],
    queryFn: async ({ signal }) => {
      const events: EventEnvelope[] = [];
      let cursor: string | null = null;
      for (let page = 0; page < TIMELINE_PAGES; page++) {
        const result: Awaited<ReturnType<typeof fetchTimelinePage>> = await fetchTimelinePage(
          projectId,
          runId ?? "",
          cursor,
          signal,
        );
        for (const e of result.items) {
          events.push({
            id: String(e.id),
            type: e.type,
            ts: e.ts,
            project_id: projectId,
            run_id: e.run_id,
            task_id: e.task_id,
            data: e.data,
          });
        }
        cursor = result.next_cursor ?? null;
        if (!cursor) break;
      }
      return events;
    },
    enabled: canTry(available) && runId !== null,
    staleTime: Infinity,
  });
}

function fetchTimelinePage(
  projectId: string,
  runId: string,
  cursor: string | null,
  signal: AbortSignal,
) {
  return call(
    api.GET("/api/v1/projects/{project_id}/runs/{run_id}/timeline", {
      params: {
        path: { project_id: projectId, run_id: runId },
        query: { limit: 500, ...(cursor ? { cursor } : {}) },
      },
      signal,
    }),
  );
}

export function useExecutionFeed(store: ExecutionStore, projectId: string) {
  const client = useQueryClient();
  const runs = useRuns(projectId);
  const viewRunId = useStore(store, (s) => s.viewRunId);
  const run = chooseRun(runs.data?.items ?? [], viewRunId);
  // A run picked from history is not followed by the live stream; its stored events are loaded.
  const pastRunId = viewRunId !== null && run?.id === viewRunId ? viewRunId : null;
  const timeline = useRunTimeline(projectId, pastRunId);
  const replayed = useRef<string | null>(null);
  const tasks = useTasks(projectId, run?.id ?? null);
  const usage = useRoleUsage(projectId, run?.id ?? null, !isTerminalRun(run));
  const streamAvailable = useEndpoint("GET /api/v1/projects/{project_id}/events");
  const runsAvailable = useEndpoint("GET /api/v1/projects/{project_id}/runs");

  // REST snapshot → store.
  const runData = runs.data;
  const taskData = tasks.data;
  useEffect(() => {
    if (!runData) return;
    executionActions.setRuns(store, runData.items);
    const current = chooseRun(runData.items, viewRunId);
    if (current && !taskData) return;
    if (current && taskData && taskData.run_id !== current.id) return;
    executionActions.hydrate(store, { run: current, tasks: taskData?.items ?? [] });
  }, [store, runData, taskData, viewRunId]);

  // Replay a viewed run's stored events once its snapshot is in the store.
  const timelineData = timeline.data;
  useEffect(() => {
    if (!pastRunId || !timelineData) return;
    if (replayed.current === pastRunId) return;
    if (store.getState().run?.id !== pastRunId) return;
    replayed.current = pastRunId;
    executionActions.apply(store, timelineData);
  });
  useEffect(() => {
    if (pastRunId === null) replayed.current = null;
  }, [pastRunId]);

  // Runs endpoint not deployed: nothing to hydrate, but the office should not spin forever.
  useEffect(() => {
    if (runsAvailable === "missing") executionActions.hydrate(store, { run: null, tasks: [] });
  }, [store, runsAvailable]);

  useEffect(() => {
    if (usage.data) executionActions.setRoleUsage(store, usage.data);
  }, [store, usage.data]);

  // An event mentioned something not loaded yet → reload the snapshot (debounced).
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    const unsubscribe = store.subscribe((state, previous) => {
      if (!state.needsRefetch || previous.needsRefetch || timer) return;
      timer = setTimeout(() => {
        timer = null;
        void client.invalidateQueries({ queryKey: executionKeys.runs(projectId) });
        void client.invalidateQueries({ queryKey: ["project", projectId, "tasks"] });
      }, REFETCH_DEBOUNCE_MS);
    });
    return () => {
      unsubscribe();
      if (timer) clearTimeout(timer);
    };
  }, [store, client, projectId]);

  // Usage events → refresh the per-role ledger totals (debounced; the ledger is the source of truth).
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    const unsubscribe = store.subscribe((state, previous) => {
      if (state.executions === previous.executions || timer) return;
      timer = setTimeout(() => {
        timer = null;
        void client.invalidateQueries({ queryKey: ["project", projectId, "role-usage"] });
      }, 3000);
    });
    return () => {
      unsubscribe();
      if (timer) clearTimeout(timer);
    };
  }, [store, client, projectId]);

  // Live events.
  useEffect(() => {
    if (!projectId || streamAvailable === "loading") return undefined;
    if (streamAvailable === "missing" || typeof EventSource === "undefined") {
      executionActions.setConnection(store, "unavailable");
      return undefined;
    }
    executionActions.setConnection(store, "connecting");
    const source = new EventSource(
      `/api/v1/projects/${encodeURIComponent(projectId)}/events?logs=1`,
      {
        withCredentials: true,
      },
    );
    let buffer: EventEnvelope[] = [];
    let timer: ReturnType<typeof setTimeout> | null = null;
    const flush = () => {
      timer = null;
      const batch = buffer;
      buffer = [];
      executionActions.apply(store, batch);
    };
    const receive = (message: MessageEvent<string>) => {
      const envelope = parseEnvelope(message);
      if (!envelope) return;
      buffer.push(envelope);
      timer ??= setTimeout(flush, FLUSH_MS);
    };
    for (const type of EVENT_TYPES) source.addEventListener(type, receive);
    source.addEventListener("reset", (message: MessageEvent<string>) => {
      if (resetReason(message.data) === "access_revoked") {
        source.close();
        executionActions.setConnection(store, "closed");
        return;
      }
      // History was archived: refetch REST state and keep listening (13 §3.1).
      void client.invalidateQueries({ queryKey: ["project", projectId] });
    });
    source.onopen = () => {
      executionActions.setConnection(store, "open");
    };
    source.onerror = () => {
      executionActions.setConnection(
        store,
        source.readyState === EventSource.CLOSED ? "closed" : "reconnecting",
      );
    };
    return () => {
      for (const type of EVENT_TYPES) source.removeEventListener(type, receive);
      source.close();
      if (timer) clearTimeout(timer);
      if (buffer.length > 0) executionActions.apply(store, buffer);
    };
  }, [store, client, projectId, streamAvailable]);

  return { runs, tasks, usage };
}
