/** Tests and quality gates (13 §2.20). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import type { GateResult, Paged, Run, TestResult, TestRun } from "@/api/contract";
import { newIdempotencyKey, projectPath, request, seg } from "@/api/request";
import type { SuiteId } from "@/features/testing/test-status";

export const testingKeys = {
  runs: (projectId: string, suite: string, status: string) =>
    ["project", projectId, "tests", suite, status] as const,
  results: (projectId: string, testRunId: string) =>
    ["project", projectId, "test-results", testRunId] as const,
  gates: (projectId: string) => ["project", projectId, "gates"] as const,
};

export function useTestRuns(projectId: string, suite: string, status: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/tests");
  const query = useQuery({
    queryKey: testingKeys.runs(projectId, suite, status),
    queryFn: ({ signal }) =>
      request<Paged<TestRun>>("GET", projectPath(projectId, "/tests"), {
        query: {
          suite_kind: suite === "all" ? null : suite,
          status: status === "all" ? null : status,
          limit: 100,
        },
        signal,
      }),
    enabled: canTry(available) && projectId !== "",
  });
  return { available, query };
}

export function useFailedResults(projectId: string, testRunId: string | null) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/tests/{test_run_id}/results");
  const query = useQuery({
    queryKey: testingKeys.results(projectId, testRunId ?? ""),
    queryFn: ({ signal }) =>
      request<Paged<TestResult>>(
        "GET",
        projectPath(projectId, `/tests/${seg(testRunId ?? "")}/results`),
        {
          query: { status: "failed" },
          signal,
        },
      ),
    enabled: canTry(available) && testRunId !== null,
  });
  return { available, query };
}

export function useGates(projectId: string) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/gates");
  const query = useQuery({
    queryKey: testingKeys.gates(projectId),
    queryFn: ({ signal }) =>
      request<{ items: GateResult[] }>("GET", projectPath(projectId, "/gates"), { signal }),
    enabled: canTry(available) && projectId !== "",
  });
  return { available, query };
}

export function useRunTests(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint("POST /api/v1/projects/{project_id}/tests/run");
  return {
    available,
    mutation: useMutation({
      mutationFn: (suites: SuiteId[]) =>
        request<Run>("POST", projectPath(projectId, "/tests/run"), {
          idempotencyKey: newIdempotencyKey(),
          body: { suites, ref: "head" },
        }),
      onSettled: () => client.invalidateQueries({ queryKey: ["project", projectId, "tests"] }),
    }),
  };
}
