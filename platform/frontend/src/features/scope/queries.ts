/**
 * Product scope (`aifp/api/v1/scope.py`): before a build, the scope analyst proposes the whole
 * product from the PRD; a person selects features, sets their priority and release, and
 * approves. Approval turns the selected features into confirmed requirements; a build of release
 * `n` is then started with `POST /execute` and `options.release` (`useStartRun`).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import { api, ApiProblem, call, type Schemas } from "@/api/http";
import { requirementKeys } from "@/features/requirements/queries";

export type Scope = Schemas["ScopeOut"];
export type ScopeItem = Schemas["ScopeItemOut"];
export type ScopeChoice = Schemas["ChoiceIn"];

export const SCOPE_OPS = {
  get: "GET /api/v1/projects/{project_id}/scope",
  propose: "POST /api/v1/projects/{project_id}/scope/propose",
  approve: "POST /api/v1/projects/{project_id}/scope/{scope_id}/approve",
  releases: "POST /api/v1/projects/{project_id}/scope/{scope_id}/releases",
} as const satisfies Record<string, Operation>;

export const scopeKeys = {
  scope: (projectId: string) => ["project", projectId, "scope"] as const,
};

/** The analyst works in a worker for one to three minutes: poll the proposal while it does. */
export const PROPOSING_POLL_MS = 5000;

/** The latest proposal (`id` is null when there is none yet). */
export function useScope(projectId: string) {
  const available = useEndpoint(SCOPE_OPS.get);
  const query = useQuery({
    queryKey: scopeKeys.scope(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/scope", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: (q) => (q.state.data?.status === "proposing" ? PROPOSING_POLL_MS : false),
  });
  return { available, query };
}

/** Start a new proposal (a new version). An open proposal is answered instead of a second one. */
export function useProposeScope(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint(SCOPE_OPS.propose);
  return {
    available,
    mutation: useMutation({
      mutationFn: () =>
        call(
          api.POST("/api/v1/projects/{project_id}/scope/propose", {
            params: { path: { project_id: projectId } },
          }),
        ),
      // The answer is the proposal itself (`proposing`): show it now, polling takes over.
      onSuccess: (scope) => {
        client.setQueryData(scopeKeys.scope(projectId), scope);
      },
      onError: () => client.invalidateQueries({ queryKey: scopeKeys.scope(projectId) }),
    }),
  };
}

/** Send every feature's choice; the selected ones become confirmed requirements. */
export function useApproveScope(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint(SCOPE_OPS.approve);
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ scopeId, items }: { scopeId: string; items: ScopeChoice[] }) =>
        call(
          api.POST("/api/v1/projects/{project_id}/scope/{scope_id}/approve", {
            params: { path: { project_id: projectId, scope_id: scopeId } },
            body: { items },
          }),
        ),
      onSuccess: (scope) => {
        client.setQueryData(scopeKeys.scope(projectId), scope);
        void client.invalidateQueries({ queryKey: requirementKeys.all(projectId) });
      },
      // Someone may have proposed again meanwhile: show what the scope is now.
      onError: () => client.invalidateQueries({ queryKey: scopeKeys.scope(projectId) }),
    }),
  };
}

/**
 * After approval: move features between the releases no build has started, or add features that
 * were left out (they become confirmed requirements). Built releases stay as they are.
 */
export function usePlanReleases(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint(SCOPE_OPS.releases);
  return {
    available,
    mutation: useMutation({
      mutationFn: ({
        scopeId,
        items,
      }: {
        scopeId: string;
        items: { id: string; release_no: number }[];
      }) =>
        call(
          api.POST("/api/v1/projects/{project_id}/scope/{scope_id}/releases", {
            params: { path: { project_id: projectId, scope_id: scopeId } },
            body: { items },
          }),
        ),
      onSuccess: (scope) => {
        client.setQueryData(scopeKeys.scope(projectId), scope);
        void client.invalidateQueries({ queryKey: requirementKeys.all(projectId) });
      },
      onError: () => client.invalidateQueries({ queryKey: scopeKeys.scope(projectId) }),
    }),
  };
}

/**
 * A 422 names its reason only in its field errors (`Select at least one feature to build`,
 * `Release 2 has no approved features…`); toasts show that reason instead of the generic title.
 */
export function readableProblem(error: unknown): unknown {
  if (error instanceof ApiProblem && !error.problem?.detail) {
    const reason = error.problem?.errors?.find((e) => e.msg)?.msg;
    if (reason) return new Error(reason);
  }
  return error;
}
