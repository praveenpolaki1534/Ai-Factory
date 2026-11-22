import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { blockersOf, storyMetrics } from "@/features/testing/findings";
import { TestingPage } from "@/features/testing/TestingPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000004";
const BASE = `/api/v1/projects/${PROJECT}`;
const PROJECT_BODY = { id: PROJECT, name: "Shopfront", my_role: "editor", status: "testing" };
const FINDINGS = "GET /api/v1/projects/{project_id}/findings";
const GATES = "GET /api/v1/projects/{project_id}/gates";
const GATE_DETAIL = "GET /api/v1/projects/{project_id}/gates/{gate_result_id}";

function finding(extra: Record<string, unknown>) {
  return {
    id: "f1",
    source: "code_review",
    severity: "error",
    confidence: "high",
    category: "correctness",
    file: "backend/app/orders.py",
    line: 12,
    summary: "The total ignores tax",
    suggested_fix: "Add the tax to the total",
    task_id: "task-1",
    task_key: "review.orders",
    status: "open",
    gate_result_id: "g1",
    commit_sha: null,
    extra: {},
    ...extra,
  };
}

function gate(id: string, type: string, status: string, blockers: number) {
  return {
    id,
    gate_type: type,
    status,
    blocking: status === "fail",
    blockers_count: blockers,
    created_at: "2026-11-05T10:21:00.000Z",
  };
}

function renderTesting() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/tests", element: <TestingPage /> }],
    { initialEntries: [`/projects/${PROJECT}/tests`] },
  );
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={createExecutionStore(PROJECT)}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
}

describe("findings on the testing page", () => {
  it("lists findings with where they are, who reported them, the fix and the status", async () => {
    const requests = stubApi({
      ...catalogRoute([FINDINGS]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/findings`]: {
        status: 200,
        body: {
          items: [
            finding({}),
            finding({
              id: "f2",
              source: "gate:security",
              severity: "warning",
              confidence: null,
              category: null,
              file: null,
              line: null,
              summary: "An old package has an advisory",
              suggested_fix: null,
              task_id: null,
              task_key: null,
              status: "listed",
            }),
            finding({
              id: "f3",
              source: "test_integrity",
              severity: "warning",
              category: "skipped_test",
              file: "backend/tests/test_orders.py",
              line: 4,
              summary: "A test no longer runs",
              suggested_fix: null,
              status: null,
            }),
          ],
          next_cursor: null,
        },
      },
    });
    renderTesting();

    const section = await screen.findByRole("region", { name: "Findings" });
    const rows = await within(section).findAllByRole("listitem");
    expect(rows).toHaveLength(3);
    const [review, security, weakened] = rows as [HTMLElement, HTMLElement, HTMLElement];

    expect(within(review).getByText("Error")).toBeInTheDocument();
    expect(within(review).getByText("Open")).toBeInTheDocument();
    expect(within(review).getByText("Code review")).toBeInTheDocument();
    expect(within(review).getByText("backend/app/orders.py:12")).toBeInTheDocument();
    expect(within(review).getByText("Add the tax to the total")).toBeInTheDocument();
    expect(within(review).getByRole("link", { name: /Open task review\.orders/ })).toHaveAttribute(
      "href",
      `/projects/${PROJECT}/tasks?task=task-1`,
    );

    expect(within(security).getByText("Listed")).toBeInTheDocument();
    expect(within(security).getByText("security gate")).toBeInTheDocument();
    expect(within(security).queryByRole("link")).not.toBeInTheDocument();

    // No status in the data: none is shown.
    expect(within(weakened).getByText("Weakened check")).toBeInTheDocument();
    expect(within(weakened).queryByText(/^(Open|Listed|Fixed)$/)).not.toBeInTheDocument();

    fireEvent.change(within(section).getByLabelText("Severity"), { target: { value: "error" } });
    fireEvent.change(within(section).getByLabelText("Source"), { target: { value: "gate" } });
    await waitFor(() => {
      expect(
        requests.some((r) => r.path === `${BASE}/findings` && r.search.includes("source=gate")),
      ).toBe(true);
    });
    const last = requests.filter((r) => r.path === `${BASE}/findings`).pop();
    expect(last?.search).toContain("severity=error");
  });

  it("says so when the run has no findings", async () => {
    stubApi({
      ...catalogRoute([FINDINGS]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/findings`]: { status: 200, body: { items: [], next_cursor: null } },
    });
    renderTesting();
    expect(await screen.findByText("No findings")).toBeInTheDocument();
  });

  it("names the missing endpoint when findings are not served yet", async () => {
    stubApi({ ...catalogRoute([]), [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY } });
    renderTesting();
    const section = await screen.findByRole("region", { name: "Findings" });
    expect(await within(section).findByText(FINDINGS)).toBeInTheDocument();
    expect(within(section).queryByLabelText("Severity")).not.toBeInTheDocument();
  });

  it("opens a gate row on its blockers and the story tests' measurements", async () => {
    const requests = stubApi({
      ...catalogRoute([GATES, GATE_DETAIL]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/gates`]: {
        status: 200,
        body: { items: [gate("g-e2e", "e2e_tests", "fail", 1)] },
      },
      [`GET ${BASE}/gates/g-e2e`]: {
        status: 200,
        body: {
          ...gate("g-e2e", "e2e_tests", "fail", 1),
          result: {
            blockers: [
              {
                id: "e2e-1",
                severity: "error",
                summary: "REQ-0003 checkout at step 'pay': timeout",
                excerpt: "TimeoutError: locator.click",
                file: "e2e/test_checkout.py",
              },
              "not a blocker",
            ],
            metrics: {
              unclean: 1,
              failing_stories: ["REQ-0003"],
              mobile_overflow: [{ test: "test_cart", story: "REQ-0002", px: 48 }],
            },
          },
        },
      },
    });
    renderTesting();

    const toggle = await screen.findByRole("button", { name: "e2e tests" });
    // Nothing is read until the row is opened.
    expect(requests.some((r) => r.path === `${BASE}/gates/g-e2e`)).toBe(false);
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");

    expect(await screen.findByText("REQ-0003 checkout at step 'pay': timeout")).toBeInTheDocument();
    expect(screen.getByText("e2e/test_checkout.py")).toBeInTheDocument();
    expect(screen.getByText("TimeoutError: locator.click")).toBeInTheDocument();
    const notes = screen.getByRole("list", { name: "Story test notes" });
    expect(notes).toHaveTextContent("Stories not verified: REQ-0003");
    expect(notes).toHaveTextContent("1 failing test ended on a screen with an uncaught error");
    expect(notes).toHaveTextContent("Wider than a phone: REQ-0002 (48px too wide)");

    fireEvent.click(toggle);
    expect(screen.queryByText("TimeoutError: locator.click")).not.toBeInTheDocument();
  });

  it("names the missing endpoint when an opened gate's detail is not served", async () => {
    stubApi({
      ...catalogRoute([GATES]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/gates`]: { status: 200, body: { items: [gate("g1", "lint", "fail", 2)] } },
    });
    renderTesting();
    fireEvent.click(await screen.findByRole("button", { name: "lint" }));
    expect(await screen.findByText(GATE_DETAIL)).toBeInTheDocument();
  });

  it("says a passed gate lists no blockers", async () => {
    stubApi({
      ...catalogRoute([GATES, GATE_DETAIL]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/gates`]: { status: 200, body: { items: [gate("g1", "lint", "pass", 0)] } },
      [`GET ${BASE}/gates/g1`]: {
        status: 200,
        body: { ...gate("g1", "lint", "pass", 0), result: { blockers: [], metrics: {} } },
      },
    });
    renderTesting();
    fireEvent.click(await screen.findByRole("button", { name: "lint" }));
    expect(await screen.findByText("This result lists no blockers.")).toBeInTheDocument();
  });
});

describe("a stored gate result, read defensively", () => {
  it("keeps only blockers that say something", () => {
    expect(blockersOf(null)).toEqual([]);
    expect(blockersOf({ blockers: "none" })).toEqual([]);
    const [only] = blockersOf({
      blockers: [{ summary: "" }, 7, { summary: "Unused import", file: "a.py", line: 3 }],
    });
    expect(only).toMatchObject({ summary: "Unused import", where: "a.py:3", excerpt: null });
  });

  it("reads the story metrics only when there is something to say", () => {
    expect(storyMetrics({ metrics: { tests: 4, passed: 4 } })).toBeNull();
    expect(storyMetrics({})).toBeNull();
    expect(
      storyMetrics({ metrics: { mobile_overflow: [{ px: "wide" }, { story: "REQ-1", px: 20 }] } }),
    ).toEqual({
      unclean: 0,
      failingStories: [],
      mobileOverflow: [{ test: "", story: "REQ-1", px: 20 }],
    });
  });
});
