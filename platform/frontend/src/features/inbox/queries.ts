/** Approvals and human questions (13 §2.13): what a run waits for from a person. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import { executionKeys } from "@/features/execution/queries";
import { useRefreshOn } from "@/features/execution/revisions";

export type Approval = Schemas["ApprovalOut"];
export type Question = Schemas["QuestionOut"];

export const inboxKeys = {
  all: (projectId: string) => ["project", projectId, "inbox"] as const,
  approvals: (projectId: string) => ["project", projectId, "inbox", "approvals"] as const,
  questions: (projectId: string) => ["project", projectId, "inbox", "questions"] as const,
};

/** Pending approvals, refreshed by `approval.*` events. */
export function usePendingApprovals(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/approvals");
  useRefreshOn("inbox", inboxKeys.all(projectId));
  const query = useQuery({
    queryKey: inboxKeys.approvals(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/approvals", {
          params: { path: { project_id: projectId }, query: { status: "pending", limit: 50 } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
  });
  return { available, query };
}

/** Open questions, refreshed by `question.*` events. */
export function useOpenQuestions(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/questions");
  useRefreshOn("inbox", inboxKeys.all(projectId));
  const query = useQuery({
    queryKey: inboxKeys.questions(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/questions", {
          params: { path: { project_id: projectId }, query: { status: "open", limit: 50 } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
  });
  return { available, query };
}

function useAfterDecision(projectId: string) {
  const client = useQueryClient();
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: inboxKeys.all(projectId) }),
      client.invalidateQueries({ queryKey: executionKeys.runs(projectId) }),
      client.invalidateQueries({ queryKey: ["project", projectId, "tasks"] }),
    ]);
}

export interface ApproveInput {
  approval: Approval;
  note: string | null;
  /** Required for `budget_overrun`: the amount added to the exhausted budget. */
  increaseUsd: string | null;
}

export function useApprove(projectId: string) {
  const refresh = useAfterDecision(projectId);
  const available = useEndpoint(
    "POST /api/v1/projects/{project_id}/approvals/{approval_id}/approve",
  );
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ approval, note, increaseUsd }: ApproveInput) =>
        call(
          api.POST("/api/v1/projects/{project_id}/approvals/{approval_id}/approve", {
            params: { path: { project_id: projectId, approval_id: approval.id } },
            // The hash pins the decision to the details the person read (13 §2.13).
            body: { note, increase_usd: increaseUsd, payload_sha256: approval.payload_sha256 },
          }),
        ),
      onSettled: refresh,
    }),
  };
}

export function useReject(projectId: string) {
  const refresh = useAfterDecision(projectId);
  const available = useEndpoint(
    "POST /api/v1/projects/{project_id}/approvals/{approval_id}/reject",
  );
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ approval, note }: { approval: Approval; note: string | null }) =>
        call(
          api.POST("/api/v1/projects/{project_id}/approvals/{approval_id}/reject", {
            params: { path: { project_id: projectId, approval_id: approval.id } },
            body: { note },
          }),
        ),
      onSettled: refresh,
    }),
  };
}

export function useAnswer(projectId: string) {
  const refresh = useAfterDecision(projectId);
  const available = useEndpoint(
    "POST /api/v1/projects/{project_id}/questions/{question_id}/answer",
  );
  return {
    available,
    mutation: useMutation({
      mutationFn: ({
        question,
        optionId,
        text,
      }: {
        question: Question;
        optionId: string | null;
        text: string | null;
      }) =>
        call(
          api.POST("/api/v1/projects/{project_id}/questions/{question_id}/answer", {
            params: { path: { project_id: projectId, question_id: question.id } },
            body: { option_id: optionId, text },
          }),
        ),
      onSettled: refresh,
    }),
  };
}

const ORDER = { viewer: 0, editor: 1, maintainer: 2 } as const;

/** Whether a project role may decide an approval that requires `required` (13 §2.13). */
export function canDecide(
  myRole: string | null | undefined,
  required: Approval["required_role"],
): boolean {
  if (myRole !== "viewer" && myRole !== "editor" && myRole !== "maintainer") return false;
  return ORDER[myRole] >= ORDER[required];
}

/** Questions are answered by editors and maintainers (`project:control_run`). */
export function canAnswer(myRole: string | null | undefined): boolean {
  return myRole === "editor" || myRole === "maintainer";
}
