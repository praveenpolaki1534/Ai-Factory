/**
 * One execution store per open project (zustand vanilla store in React context).
 *
 * Components select the smallest slice they need (`useAgent(role)`, `useExecution(s => s.run)`),
 * and the reducer keeps unchanged slices by reference, so one agent's event never re-renders the
 * whole office (requirement: individual agent state updates).
 */
import { createContext, useContext } from "react";
import { createStore, type StoreApi, useStore } from "zustand";

import type { EventEnvelope, Run } from "@/api/contract";
import type { AgentView, ExecutionState, Usage } from "@/features/execution/model";
import { isTerminalRun } from "@/features/execution/queries";
import {
  applyEvents,
  emptyState,
  hydrate,
  setRoleUsage,
  type Snapshot,
} from "@/features/execution/reducer";

export type StreamState =
  "idle" | "connecting" | "open" | "reconnecting" | "closed" | "unavailable";

export interface ExecutionStoreState extends ExecutionState {
  /** "live" data comes from the API; "demo" is the isolated simulated replay (clearly labelled). */
  source: "live" | "demo";
  connection: StreamState;
  hydrated: boolean;
  /** Recent runs, newest first (REST). */
  runs: Run[];
  /** A run the person chose to look at; null follows the active run, else the latest one. */
  viewRunId: string | null;
}

const NO_RUNS: Run[] = [];

/** The run that is going on now (controls act on it, whatever run is being viewed). */
export function activeRun(state: Pick<ExecutionStoreState, "runs" | "run">): Run | null {
  return state.runs.find((r) => !isTerminalRun(r)) ?? (isTerminalRun(state.run) ? null : state.run);
}

export type ExecutionStore = StoreApi<ExecutionStoreState>;

export function createExecutionStore(
  projectId: string,
  source: "live" | "demo" = "live",
): ExecutionStore {
  return createStore<ExecutionStoreState>(() => ({
    ...emptyState(projectId),
    source,
    connection: "idle",
    hydrated: false,
    runs: NO_RUNS,
    viewRunId: null,
  }));
}

export const executionActions = {
  hydrate(store: ExecutionStore, snapshot: Snapshot) {
    store.setState((s) => ({ ...hydrate(s, snapshot), hydrated: true }));
  },
  apply(store: ExecutionStore, events: EventEnvelope[]) {
    store.setState((s) => {
      const next = applyEvents(s, events);
      return next === s ? s : { ...s, ...next };
    });
  },
  setRoleUsage(store: ExecutionStore, usage: Record<string, Usage>) {
    store.setState((s) => ({ ...s, ...setRoleUsage(s, usage) }));
  },
  setRuns(store: ExecutionStore, runs: Run[]) {
    store.setState((s) => (s.runs === runs ? s : { ...s, runs }));
  },
  viewRun(store: ExecutionStore, runId: string | null) {
    store.setState((s) => (s.viewRunId === runId ? s : { ...s, viewRunId: runId }));
  },
  setConnection(store: ExecutionStore, connection: StreamState) {
    store.setState((s) => (s.connection === connection ? s : { ...s, connection }));
  },
  reset(store: ExecutionStore) {
    store.setState((s) => ({
      ...emptyState(s.projectId),
      source: s.source,
      connection: s.connection,
      hydrated: false,
      runs: s.runs,
      viewRunId: s.viewRunId,
    }));
  },
};

export const ExecutionContext = createContext<ExecutionStore | null>(null);

export function useExecutionStore(): ExecutionStore | null {
  return useContext(ExecutionContext);
}

function requireStore(store: ExecutionStore | null): ExecutionStore {
  if (!store) throw new Error("useExecution must be used inside an ExecutionProvider");
  return store;
}

export function useExecution<T>(selector: (state: ExecutionStoreState) => T): T {
  return useStore(requireStore(useContext(ExecutionContext)), selector);
}

const NO_AGENT: AgentView | undefined = undefined;

export function useAgent(role: string): AgentView | undefined {
  return useExecution((s) => s.agents[role] ?? NO_AGENT);
}
