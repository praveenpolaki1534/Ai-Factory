/**
 * A feature asked for in a person's own words (`aifp/agents/scope_requests.py`). The analyst
 * checks it against the scope in a worker: already there (chosen if it was left out), added to a
 * related feature (or, when that one is built, a change in the next release), a new feature, or
 * not a feature at all. The page polls the outcome, then reads the scope again.
 */
import { useMutation, useQuery } from "@tanstack/react-query";
import { useCallback, useState } from "react";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";

export type FeatureRequest = Schemas["FeatureRequestOut"];

export const REQUEST_OPS = {
  create: "POST /api/v1/projects/{project_id}/scope/{scope_id}/requests",
  get: "GET /api/v1/projects/{project_id}/scope/requests/{request_id}",
} as const satisfies Record<string, Operation>;

/** The analyst answers in seconds to a minute: poll while it checks. */
export const REQUEST_POLL_MS = 2500;
export const MAX_REQUEST_CHARS = 2000;

export const requestKeys = {
  one: (projectId: string, requestId: number) =>
    ["project", projectId, "scope", "requests", requestId] as const,
};

export interface FeatureAsk {
  scopeId: string;
  text: string;
  /** Where to put it; null lets the platform choose. */
  releaseNo: number | null;
}

export function useAskForFeature(projectId: string) {
  const available = useEndpoint(REQUEST_OPS.create);
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ scopeId, text, releaseNo }: FeatureAsk) =>
        call(
          api.POST("/api/v1/projects/{project_id}/scope/{scope_id}/requests", {
            params: { path: { project_id: projectId, scope_id: scopeId } },
            body: { text, release_no: releaseNo },
          }),
        ),
    }),
  };
}

/**
 * The page's side of feature requests: whether to offer them (editors, when the API serves
 * them), the panel's open state, and the feature to show on the board afterwards.
 */
export function useFeatureAsking(canWrite: boolean, setLayout: (layout: "board") => void) {
  const available = useEndpoint(REQUEST_OPS.create);
  const [panel, setPanel] = useState(false);
  const [focus, setFocus] = useState<{ id: string; at: number } | null>(null);
  const open = useCallback(() => {
    setPanel(true);
  }, []);
  const close = useCallback(() => {
    setPanel(false);
  }, []);
  const show = useCallback(
    (id: string) => {
      setLayout("board");
      setFocus({ id, at: Date.now() });
    },
    [setLayout],
  );
  return { offered: canWrite && canTry(available) && !panel, panel, open, close, show, focus };
}

export function useFeatureRequest(projectId: string, requestId: number | null) {
  const available = useEndpoint(REQUEST_OPS.get);
  return useQuery({
    queryKey: requestKeys.one(projectId, requestId ?? 0),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/scope/requests/{request_id}", {
          params: { path: { project_id: projectId, request_id: requestId ?? 0 } },
          signal,
        }),
      ),
    enabled: requestId !== null && canTry(available) && projectId !== "",
    refetchInterval: (q) => (q.state.data?.status === "checking" ? REQUEST_POLL_MS : false),
  });
}
