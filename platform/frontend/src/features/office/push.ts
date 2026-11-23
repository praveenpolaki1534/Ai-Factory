/** Pushing an extend project's delivered feature to a new branch of the repository its code was
 * imported from (17 §5.4, 13 §2.17a): asked for by a maintainer with a token that can write to
 * it, done by the worker in an import sandbox; the run's push status says how it went. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import { projectPath, request } from "@/api/request";

export type PushStatus = Schemas["PushOut"];
export type PushRequest = Schemas["PushIn"];

const STATUS_OP = "GET /api/v1/projects/{project_id}/runs/{run_id}/push" as const;
const PUSH_OP = "POST /api/v1/projects/{project_id}/runs/{run_id}/push" as const;

/** A push the worker has not finished yet. */
export function isUnderWay(status: PushStatus["status"] | undefined): boolean {
  return status === "queued" || status === "pushing";
}

/** The branch a push goes to when the person names none (as the api chooses it). */
export function defaultBranch(runNo: number): string {
  return `ai-factory/feature-${String(runNo)}`;
}

function pushKey(projectId: string, runId: string) {
  return ["project", projectId, "run", runId, "push"] as const;
}

interface SourceItem {
  kind: string;
  status: string;
}

/** Whether the project's code was imported from a Git repository: only then can it go back. */
export function useImportedFromGit(projectId: string): boolean {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/sources");
  const query = useQuery({
    queryKey: ["project", projectId, "sources"],
    queryFn: ({ signal }) =>
      request<{ items: SourceItem[] }>("GET", projectPath(projectId, "/sources"), { signal }),
    enabled: canTry(available) && projectId !== "",
    staleTime: 60_000,
  });
  return (query.data?.items ?? []).some((s) => s.kind === "git" && s.status === "imported");
}

/** The run's push, followed every 3 s while the worker is pushing. */
export function usePushStatus(projectId: string, runId: string, enabled: boolean) {
  const read = useEndpoint(STATUS_OP);
  const write = useEndpoint(PUSH_OP);
  const served = canTry(read) && canTry(write);
  const status = useQuery({
    queryKey: pushKey(projectId, runId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/runs/{run_id}/push", {
          params: { path: { project_id: projectId, run_id: runId } },
          signal,
        }),
      ),
    enabled: enabled && served && projectId !== "" && runId !== "",
    refetchInterval: (query) => (isUnderWay(query.state.data?.status) ? 3_000 : false),
  });
  return { served, status };
}

export function usePush(projectId: string, runId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: PushRequest) =>
      call(
        api.POST("/api/v1/projects/{project_id}/runs/{run_id}/push", {
          params: { path: { project_id: projectId, run_id: runId } },
          body,
        }),
      ),
    onSuccess: (push) => {
      client.setQueryData(pushKey(projectId, runId), push);
    },
  });
}
