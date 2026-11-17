/** Live preview (13 §2.18). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import type { PreviewState } from "@/api/contract";
import { projectPath, request, seg } from "@/api/request";
import { isTransitional } from "@/features/preview/preview-status";
import type { PreviewUrl } from "@/features/preview/types";

export const previewKeys = {
  state: (projectId: string) => ["project", projectId, "preview"] as const,
};

function anyTransitional(state: PreviewState | undefined): boolean {
  if (!state) return false;
  return (
    (state.sandbox !== null && isTransitional(state.sandbox.status)) ||
    state.sessions.some((s) => isTransitional(s.status))
  );
}

export function usePreviewState(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/preview");
  const query = useQuery({
    queryKey: previewKeys.state(projectId),
    queryFn: ({ signal }) =>
      request<PreviewState>("GET", projectPath(projectId, "/preview"), { signal }),
    enabled: canTry(available) && projectId !== "",
    // Poll only while something is starting or stopping; events cover the rest.
    refetchInterval: (q) => (anyTransitional(q.state.data) ? 3000 : false),
  });
  return { available, query };
}

function useInvalidatePreview(projectId: string) {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: previewKeys.state(projectId) });
}

export function useStartPreview(projectId: string) {
  const invalidate = useInvalidatePreview(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/preview/start");
  return {
    available,
    mutation: useMutation({
      // "head": the project's checkpoint; "run": what the active build has merged so far, with
      // an overlay of the work still in progress (the api falls back to the checkpoint).
      mutationFn: (ref: "head" | "run") =>
        request<PreviewState>("POST", projectPath(projectId, "/preview/start"), {
          body: { ref, services: null },
        }),
      onSettled: invalidate,
    }),
  };
}

export function useStopPreview(projectId: string) {
  const invalidate = useInvalidatePreview(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/preview/stop");
  return {
    available,
    mutation: useMutation({
      mutationFn: () => request<unknown>("POST", projectPath(projectId, "/preview/stop")),
      onSettled: invalidate,
    }),
  };
}

export function useRestartPreview(projectId: string) {
  const invalidate = useInvalidatePreview(projectId);
  const available = useEndpoint("POST /api/v1/projects/{project_id}/preview/restart");
  return {
    available,
    mutation: useMutation({
      mutationFn: (service: string | null) =>
        request<unknown>("POST", projectPath(projectId, "/preview/restart"), {
          body: service ? { service } : {},
        }),
      onSettled: invalidate,
    }),
  };
}

/** Issue a fresh single-use exchange URL for one preview session (09 SC-35). */
export function useIssuePreviewUrl(projectId: string) {
  const available = useEndpoint("POST /api/v1/projects/{project_id}/preview/{preview_id}/url");
  return {
    available,
    mutation: useMutation({
      mutationFn: (previewId: string) =>
        request<PreviewUrl>("POST", projectPath(projectId, `/preview/${seg(previewId)}/url`)),
    }),
  };
}

export function canEditProject(role: string | null | undefined): boolean {
  return role === "editor" || role === "maintainer";
}
