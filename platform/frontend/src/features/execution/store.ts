/**
 * One execution store per open project (zustand vanilla store in React context).
 *
 * Components select the smallest slice they need (`useAgent(role)`, `useExecution(s => s.run)`),
 * and the reducer keeps unchanged slices by reference, so one agent's event never re-renders the
 * whole office (requirement: individual agent state updates).
 */
import { createContext, useContext } from "react";
import { createStore, type StoreApi, useStore } from "zustand";

import type { EventEnvelope } from "@/api/contract";
import type { AgentView, ExecutionState, Usage } from "@/features/execution/model";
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
  setConnection(store: ExecutionStore, connection: StreamState) {
    store.setState((s) => (s.connection === connection ? s : { ...s, connection }));
  },
  reset(store: ExecutionStore) {
    store.setState((s) => ({
      ...emptyState(s.projectId),
      source: s.source,
      connection: s.connection,
      hydrated: false,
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
