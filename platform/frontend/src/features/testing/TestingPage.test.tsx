import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { TestingPage } from "@/features/testing/TestingPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000003";
const BASE = `/api/v1/projects/${PROJECT}`;
const PROJECT_BODY = { id: PROJECT, name: "Shopfront", my_role: "editor", status: "testing" };

function run(
  id: string,
  suite: string,
  status: string,
  total: number,
  failed: number,
  created: string,
  coverage: number | null,
) {
  return {
    id,
    suite_kind: suite,
    framework: suite === "unit" ? "pytest" : "vitest",
    status,
    exit_code: failed > 0 ? 1 : 0,
    // The served shape (TestRunOut, quality.py).
    task_id: null,
    is_baseline: false,
    command: ["pytest", "-q"],
    commit_sha: null,
    tests_total: total,
    tests_passed: total - failed,
    tests_failed: failed,
    tests_skipped: 0,
    tests_errored: 0,
    coverage_line_pct: coverage,
    duration_ms: 1200,
    run_id: null,
    started_at: created,
    completed_at: created,
    created_at: created,
  };
}

function renderTesting() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/tests", element: <TestingPage /> }],
    {
      initialEntries: [`/projects/${PROJECT}/tests`],
    },
  );
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={createExecutionStore(PROJECT)}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
}

describe("testing page", () => {
  it("computes the pass rate from the latest run per suite and runs selected suites", async () => {
    const requests = stubApi({
      ...catalogRoute([
        "GET /api/v1/projects/{project_id}/tests",
        "GET /api/v1/projects/{project_id}/gates",
        "POST /api/v1/projects/{project_id}/tests/run",
      ]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/tests`]: {
        status: 200,
        body: {
          items: [
            run("t3", "api", "failed", 5, 1, "2026-11-05T10:20:00.000Z", null),
            run("t2", "unit", "passed", 10, 0, "2026-11-05T10:10:00.000Z", 81.5),
            // Older unit run: superseded by t2, must not count. It is a modernize run's baseline.
            {
              ...run("t1", "unit", "failed", 10, 4, "2026-11-05T09:00:00.000Z", 60),
              is_baseline: true,
            },
          ],
          next_cursor: null,
        },
      },
      [`GET ${BASE}/gates`]: {
        status: 200,
        body: {
          items: [
            {
              id: "g1",
              gate_type: "unit_tests",
              status: "pass",
              blocking: true,
              blockers_count: 0,
              created_at: "2026-11-05T10:11:00.000Z",
            },
            {
              id: "g2",
              gate_type: "api_tests",
              status: "fail",
              blocking: true,
              blockers_count: 1,
              created_at: "2026-11-05T10:21:00.000Z",
            },
          ],
        },
      },
      [`POST ${BASE}/tests/run`]: {
        status: 202,
        body: { id: "run_9", run_no: 9, kind: "test", status: "queued" },
      },
    });
    renderTesting();

    const passRate = await screen.findByRole("region", { name: "Pass rate" });
    // (10 + 4) passed of 15 executed in the latest unit and api runs.
    expect(within(passRate).getByText("93.3%")).toBeInTheDocument();
    expect(
      within(screen.getByRole("region", { name: "Failed tests" })).getByText("1"),
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole("region", { name: "Line coverage" })).getByText("81.5%"),
    ).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "api tests" })).toBeInTheDocument();
    expect(screen.getByText("Fail")).toBeInTheDocument();
    // Only the run recorded on the untouched code is marked as the baseline.
    expect(screen.getAllByText("Baseline")).toHaveLength(1);

    // End-to-end suites are not served, so they are not offered.
    expect(screen.queryByRole("checkbox", { name: "End to end" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: "Integration" }));
    fireEvent.click(screen.getByRole("button", { name: "Run tests" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST" && r.path === `${BASE}/tests/run`)).toBe(
        true,
      );
    });
    const post = requests.find((r) => r.method === "POST" && r.path === `${BASE}/tests/run`);
    expect(JSON.parse(post?.body ?? "{}")).toEqual({
      suites: ["unit", "api", "integration"],
      ref: "head",
    });
    expect(post?.headers.get("Idempotency-Key")).toBeTruthy();
  });

  it("names the missing endpoint when test results are not served yet", async () => {
    stubApi({ ...catalogRoute([]), [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY } });
    renderTesting();
    expect(
      await screen.findByText("Test results is not served by the API yet"),
    ).toBeInTheDocument();
    expect(screen.getByText("GET /api/v1/projects/{project_id}/tests")).toBeInTheDocument();
  });
});
