/**
 * Clarifying questions about the requirements (`aifp/requirements/questions.py`): the analyst's
 * ambiguity notes and the conflicts nobody could resolve, asked once before the build. An answer
 * becomes a confirmed clarification on the requirement. Nothing waits for them: approving the
 * scope records the unanswered ones as assumptions.
 *
 * The routes are newer than the generated schema, so they use `request()` with these types.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import { projectPath, request, seg } from "@/api/request";
import { requirementKeys } from "@/features/requirements/queries";

export interface ScopeQuestionOption {
  id: string;
  label: string;
}

export interface ScopeQuestion {
  id: string;
  kind: "ambiguity" | "conflict";
  requirement_keys: string[];
  question: string;
  options: ScopeQuestionOption[];
  /** The suggested answer, when the requirement's note named alternatives. */
  default_option: string | null;
  note: string | null;
  status: "open" | "answered" | "assumed" | "cancelled";
  answer: { option_id?: string | null; text?: string | null; assumption?: string } | null;
  answered_by: string | null;
  answered_at: string | null;
  created_at: string;
}

export interface ScopeQuestions {
  items: ScopeQuestion[];
  open: number;
}

export interface ScopeAnswer {
  questionId: string;
  optionId: string | null;
  text: string | null;
}

export const QUESTION_OPS = {
  list: "GET /api/v1/projects/{project_id}/scope/questions",
  answer: "POST /api/v1/projects/{project_id}/scope/questions/{question_id}/answer",
} as const satisfies Record<string, Operation>;

export const MAX_ANSWER_CHARS = 2000;

export const questionKeys = {
  all: (projectId: string) => ["project", projectId, "scope", "questions"] as const,
};

/** Every question of the project, the open ones first. */
export function useScopeQuestions(projectId: string) {
  const available = useEndpoint(QUESTION_OPS.list);
  const query = useQuery({
    queryKey: questionKeys.all(projectId),
    queryFn: ({ signal }) =>
      request<ScopeQuestions>("GET", projectPath(projectId, "/scope/questions"), { signal }),
    enabled: canTry(available) && projectId !== "",
  });
  return { available, query };
}

/** Answer one question; the requirement it is about changes, so the specification is read again. */
export function useAnswerScopeQuestion(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint(QUESTION_OPS.answer);
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ questionId, optionId, text }: ScopeAnswer) =>
        request<ScopeQuestion>(
          "POST",
          projectPath(projectId, `/scope/questions/${seg(questionId)}/answer`),
          { body: { option_id: optionId, text } },
        ),
      onSettled: () =>
        Promise.all([
          client.invalidateQueries({ queryKey: questionKeys.all(projectId) }),
          client.invalidateQueries({ queryKey: requirementKeys.all(projectId) }),
        ]),
    }),
  };
}
