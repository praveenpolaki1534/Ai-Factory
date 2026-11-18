/**
 * The change conversation beside the preview (`aifp/api/v1/changes.py`): each `feature` run as
 * the request a person wrote, its progress and its outcome. A change is started with
 * `POST /features` (`useStartRun`, mode `feature`); its plan is approved or rejected with the
 * inbox's approval routes.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import { executionKeys } from "@/features/execution/queries";

export type Change = Schemas["ChangeOut"];

export const CHANGE_OPS = {
  list: "GET /api/v1/projects/{project_id}/changes",
  approve: "POST /api/v1/projects/{project_id}/approvals/{approval_id}/approve",
  reject: "POST /api/v1/projects/{project_id}/approvals/{approval_id}/reject",
} as const satisfies Record<string, Operation>;

export const changeKeys = {
  list: (projectId: string) => ["project", projectId, "changes"] as const,
};

const ACTIVE: ReadonlySet<string> = new Set([
  "queued",
  "running",
  "paused",
  "waiting_approval",
  "budget_exhausted",
]);

export function isActiveChange(change: Pick<Change, "status">): boolean {
  return ACTIVE.has(change.status);
}

/** Polled while a change is in progress, so the conversation follows it. */
export const CHANGES_POLL_MS = 5000;

export function useChanges(projectId: string) {
  const available = useEndpoint(CHANGE_OPS.list);
  const query = useQuery({
    queryKey: changeKeys.list(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/changes", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: (q) =>
      (q.state.data?.items ?? []).some(isActiveChange) ? CHANGES_POLL_MS : false,
  });
  return { available, query };
}

/**
 * Between the person's words and what the platform adds for a follow-up ("make it bigger"):
 * the earlier changes of the conversation, so the planner knows what "it" is.
 */
export const EARLIER = "\n\n---\nEarlier changes in this conversation, already built:";

/** The request as the person wrote it, without the context the platform added. */
export function ownWords(request: string): string {
  return request.split(EARLIER)[0] ?? request;
}

export function withContext(text: string, changes: readonly Change[]): string {
  const earlier = changes
    .filter((change) => change.status === "completed")
    .slice(-3)
    .map((change) => `- #${String(change.run_no)}: ${ownWords(change.request).slice(0, 300)}`);
  return earlier.length > 0 ? `${text}${EARLIER}\n${earlier.join("\n")}` : text;
}

export interface Decision {
  approvalId: string;
  approve: boolean;
  payloadSha256: string | null;
}

/** Approve or reject a change's plan, from the conversation. */
export function useDecidePlan(projectId: string) {
  const client = useQueryClient();
  const approve = useEndpoint(CHANGE_OPS.approve);
  return {
    available: approve,
    mutation: useMutation({
      mutationFn: ({ approvalId, approve: yes, payloadSha256 }: Decision) =>
        yes
          ? call(
              api.POST("/api/v1/projects/{project_id}/approvals/{approval_id}/approve", {
                params: { path: { project_id: projectId, approval_id: approvalId } },
                body: payloadSha256 ? { payload_sha256: payloadSha256 } : {},
              }),
            )
          : call(
              api.POST("/api/v1/projects/{project_id}/approvals/{approval_id}/reject", {
                params: { path: { project_id: projectId, approval_id: approvalId } },
                body: {},
              }),
            ),
      onSettled: () =>
        Promise.all([
          client.invalidateQueries({ queryKey: changeKeys.list(projectId) }),
          client.invalidateQueries({ queryKey: executionKeys.runs(projectId) }),
        ]),
    }),
  };
}
