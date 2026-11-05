/** Log backfill, sandboxes and terminal tickets (13 §2.19, §4.1). */
import { useMutation, useQuery } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import type { Paged, Sandbox } from "@/api/contract";
import { projectPath, request, seg } from "@/api/request";
import type { LogPage } from "@/features/logs/log-rows";
import type { TerminalTicket } from "@/features/preview/types";

const BACKFILL_LIMIT = 1000;

/** Older lines from the archive; newer ones arrive as `log.lines` events. */
export function useLogBackfill(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/logs");
  const query = useQuery({
    queryKey: ["project", projectId, "logs", "backfill"],
    queryFn: ({ signal }) =>
      request<LogPage>("GET", projectPath(projectId, "/logs"), {
        query: { limit: BACKFILL_LIMIT },
        signal,
      }),
    enabled: canTry(available) && projectId !== "",
    staleTime: Infinity,
  });
  return { available, query };
}

export function useSandboxes(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/sandboxes");
  const query = useQuery({
    queryKey: ["project", projectId, "sandboxes"],
    queryFn: ({ signal }) =>
      request<Paged<Sandbox>>("GET", projectPath(projectId, "/sandboxes"), { signal }),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: 30_000,
  });
  return { available, query };
}

export function useTerminalTicket(projectId: string) {
  const available = useEndpoint(
    "POST /api/v1/projects/{project_id}/sandboxes/{sandbox_id}/terminal/ticket",
  );
  return {
    available,
    mutation: useMutation({
      mutationFn: (sandboxId: string) =>
        request<TerminalTicket>(
          "POST",
          projectPath(projectId, `/sandboxes/${seg(sandboxId)}/terminal/ticket`),
        ),
    }),
  };
}
