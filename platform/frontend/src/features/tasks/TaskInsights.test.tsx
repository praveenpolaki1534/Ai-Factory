import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";

import type { PlanEdge, Task } from "@/api/contract";
import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { neighbours } from "@/features/tasks/neighbours";
import {
  TaskCostSection,
  TaskDependencySection,
  TaskIntegritySection,
} from "@/features/tasks/TaskInsights";
import { TaskManagerPage } from "@/features/tasks/TaskManagerPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000005";
const BASE = `/api/v1/projects/${PROJECT}`;
const USAGE = "GET /api/v1/projects/{project_id}/usage";
const FINDINGS = "GET /api/v1/projects/{project_id}/findings";
const SINCE = "2026-09-01T08:30:00.000Z";

function task(id: string, title: string): Task {
  return {
    id,
    run_id: "run-1",
    key: `backend.${id}`,
    role: "backend_dev",
    task_type: "implement",
    title,
    status: "completed",
    wait_reason: null,
    blocked_reason: null,
    priority: 50,
    critical_path: 0,
    owned_paths: [],
    gates: ["unit_tests"],
    requirement_keys: [],
    is_mandatory: true,
    attempt_count: 1,
    max_attempts: 3,
    retry_at: null,
    inserted_cause: "plan",
    started_at: null,
    completed_at: null,
  };
}

const TASKS: Record<string, Task> = {
  t1: task("t1", "Data model"),
  t2: task("t2", "Orders API"),
  t3: task("t3", "Orders screen"),
};
const EDGES: PlanEdge[] = [
  { from: "t1", to: "t2", kind: "hard" },
  { from: "t2", to: "t3", kind: "hard" },
  { from: "t2", to: "t-other-run", kind: "hard" },
];

function totals(cost: string, input: number, output: number) {
  return {
    calls: 4,
    failed_calls: 1,
    input_tokens: input,
    output_tokens: output,
    cache_read_input_tokens: 30000,
    cache_write_input_tokens: 0,
    cost_usd: cost,
    failed_cost_usd: "0.020000",
    cache_hit_ratio: null,
  };
}

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

describe("task cost", () => {
  it("shows what the task spent and its tokens from the usage grouped by task", async () => {
    const requests = stubApi({
      ...catalogRoute([USAGE]),
      [`GET ${BASE}/usage`]: {
        status: 200,
        body: {
          group_by: "task",
          from: "2026-10-24",
          to: "2026-11-23",
          groups: [
            { key: "t1", label: null, ...totals("9.000000", 1, 1) },
            { key: "t2", label: null, ...totals("0.412000", 21877, 512) },
          ],
          totals: totals("9.412000", 21878, 513),
        },
      },
    });
    wrap(<TaskCostSection projectId={PROJECT} runId="run-1" taskId="t2" since={SINCE} />);
    const section = await screen.findByRole("region", { name: "Task cost" });
    expect(await within(section).findByText(/\$0\.412/)).toBeInTheDocument();
    expect(section).toHaveTextContent("($0.02 on failed calls)");
    expect(section).toHaveTextContent("21.9K in · 512 out");
    expect(section).toHaveTextContent("Read from cache30.0K");
    expect(section).toHaveTextContent("4 (1 failed)");
    const usage = requests.find((r) => r.path === `${BASE}/usage`);
    expect(usage?.search).toContain("group_by=task");
    expect(usage?.search).toContain("run_id=run-1");
    // From the day the run began: the report's default is only the last 30 days.
    expect(usage?.search).toContain("from=2026-09-01");
  });

  it("says so when no model call is recorded for the task", async () => {
    stubApi({
      ...catalogRoute([USAGE]),
      [`GET ${BASE}/usage`]: {
        status: 200,
        body: {
          group_by: "task",
          from: "2026-10-24",
          to: "2026-11-23",
          groups: [],
          totals: totals("0.000000", 0, 0),
        },
      },
    });
    wrap(<TaskCostSection projectId={PROJECT} runId="run-1" taskId="t2" since={SINCE} />);
    expect(await screen.findByText("No model call is recorded for this task.")).toBeInTheDocument();
  });

  it("names the missing endpoint when usage is not served", async () => {
    stubApi({ ...catalogRoute([]) });
    wrap(<TaskCostSection projectId={PROJECT} runId="run-1" taskId="t2" since={SINCE} />);
    expect(await screen.findByText(USAGE)).toBeInTheDocument();
  });
});

describe("task dependencies", () => {
  it("names the tasks on both ends of the plan's edges and opens the one clicked", () => {
    const onSelect = vi.fn();
    wrap(
      <TaskDependencySection
        taskId="t2"
        edges={EDGES}
        dependsOn={[]}
        tasks={TASKS}
        onSelect={onSelect}
      />,
    );
    const upstream = screen.getByRole("list", { name: "Depends on" });
    expect(within(upstream).getByRole("button", { name: "Data model" })).toBeInTheDocument();
    const downstream = screen.getByRole("list", { name: "Needed by" });
    expect(within(downstream).getAllByRole("listitem")).toHaveLength(2);
    // A task the store does not hold is named by its id, not invented.
    expect(within(downstream).getByText("t-other-run")).toBeInTheDocument();
    fireEvent.click(within(downstream).getByRole("button", { name: "Orders screen" }));
    expect(onSelect).toHaveBeenCalledWith("t3");
  });

  it("uses the task's own depends_on until the plan's edges are there", () => {
    expect(neighbours("t2", [], ["t1"])).toEqual({ upstream: ["t1"], downstream: [] });
    expect(neighbours("t2", EDGES, ["t9"]).upstream).toEqual(["t1"]);
  });

  it("says so for a task with no dependencies either way", () => {
    wrap(
      <TaskDependencySection
        taskId="t1"
        edges={[]}
        dependsOn={[]}
        tasks={TASKS}
        onSelect={vi.fn()}
      />,
    );
    expect(
      screen.getByText("This task waits for no other task, and none waits for it."),
    ).toBeInTheDocument();
  });
});

describe("weakened checks of a task", () => {
  const body = {
    items: [
      {
        id: "t2:integrity-1",
        source: "test_integrity",
        severity: "warning",
        confidence: null,
        category: "skipped_test",
        file: "backend/tests/test_orders.py",
        line: 4,
        summary: "a test no longer runs or counts: @pytest.mark.skip",
        suggested_fix: null,
        task_id: "t2",
        task_key: "backend.t2",
        status: "listed",
        gate_result_id: null,
        commit_sha: null,
        extra: {},
      },
    ],
    next_cursor: null,
  };

  it("warns in plain words and lists what was weakened", async () => {
    const requests = stubApi({
      ...catalogRoute([FINDINGS]),
      [`GET ${BASE}/findings`]: { status: 200, body },
    });
    wrap(<TaskIntegritySection projectId={PROJECT} taskId="t2" />);
    const section = await screen.findByRole("region", { name: "Weakened checks" });
    expect(within(section).getByText("This task weakened checks")).toBeInTheDocument();
    expect(section).toHaveTextContent("a test no longer runs or counts: @pytest.mark.skip");
    expect(section).toHaveTextContent("skipped test · backend/tests/test_orders.py:4");
    const asked = requests.find((r) => r.path === `${BASE}/findings`);
    expect(asked?.search).toContain("source=test_integrity");
    expect(asked?.search).toContain("task_id=t2");
  });

  it("shows nothing for a task that weakened nothing, or when findings are not served", async () => {
    const requests = stubApi({
      ...catalogRoute([FINDINGS]),
      [`GET ${BASE}/findings`]: { status: 200, body: { items: [], next_cursor: null } },
    });
    wrap(<TaskIntegritySection projectId={PROJECT} taskId="t1" />);
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/findings`)).toBe(true);
    });
    expect(screen.queryByText("This task weakened checks")).not.toBeInTheDocument();
  });

  it("does not ask for findings the API does not serve", async () => {
    const requests = stubApi({ ...catalogRoute([]) });
    wrap(<TaskIntegritySection projectId={PROJECT} taskId="t1" />);
    await waitFor(() => {
      expect(requests.some((r) => r.path === "/api/v1/openapi.json")).toBe(true);
    });
    expect(requests.some((r) => r.path === `${BASE}/findings`)).toBe(false);
    expect(screen.queryByText("This task weakened checks")).not.toBeInTheDocument();
  });
});

describe("task manager", () => {
  it("opens the task named in the link on its details", async () => {
    stubApi({ ...catalogRoute([]) });
    const store = createExecutionStore(PROJECT);
    store.setState({ tasks: TASKS });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const router = createMemoryRouter(
      [{ path: "/projects/:projectId/tasks", element: <TaskManagerPage /> }],
      { initialEntries: [`/projects/${PROJECT}/tasks?task=t2`] },
    );
    render(
      <QueryClientProvider client={client}>
        <StaticExecutionProvider store={store}>
          <RouterProvider router={router} />
        </StaticExecutionProvider>
      </QueryClientProvider>,
    );
    const panel = await screen.findByRole("complementary", { name: "Task details" });
    expect(within(panel).getByRole("heading", { name: "Orders API" })).toBeInTheDocument();
    expect(within(panel).getByRole("region", { name: "Task dependencies" })).toBeInTheDocument();
    expect(await within(panel).findByText(USAGE)).toBeInTheDocument();
  });
});
