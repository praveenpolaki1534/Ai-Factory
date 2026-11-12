import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import type { Run } from "@/api/contract";
import { DeliveryPage } from "@/features/delivery/DeliveryPage";
import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore, executionActions } from "@/features/execution/store";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000009";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "GET /api/v1/projects/{project_id}/gates",
  "GET /api/v1/projects/{project_id}/traceability",
  "GET /api/v1/projects/{project_id}/spec",
];

function project(status: string) {
  return {
    id: PROJECT,
    name: "Shopfront",
    mode: "new",
    status,
    description: "An online shop.",
    my_role: "owner",
    tech_stack: { frontend: "React" },
  };
}

function run(status: Run["status"], failure_reason: string | null = null): Run {
  return {
    id: "run-1",
    project_id: PROJECT,
    run_no: 1,
    kind: "build",
    status,
    phase: null,
    failure_reason,
    cancel_reason: null,
    trigger: "user",
    requested_by: null,
    plan_version: 1,
    git_branch: null,
    parent_run_id: null,
    cancel_requested_at: null,
    pause_requested_at: null,
    pause_mode: null,
    summary: {},
    started_at: "2026-11-12T09:00:00.000Z",
    completed_at: status === "completed" || status === "failed" ? "2026-11-12T10:00:00.000Z" : null,
    created_at: "2026-11-12T09:00:00.000Z",
    updated_at: "2026-11-12T10:00:00.000Z",
  };
}

function traceRow(key: string, impl: string) {
  return {
    id: key,
    req_key: key,
    kind: "functional",
    title: `Feature ${key}`,
    priority: "must",
    req_status: "approved",
    impl_status: impl,
    sources: [],
    tasks: [],
    files: [],
    endpoints: [],
    tests: [],
    gates: [],
  };
}

function routes(status: string, gateStatus: string, impl: string) {
  return {
    ...catalogRoute(OPS),
    [`GET ${BASE}`]: { status: 200, body: project(status) },
    [`GET ${BASE}/gates`]: {
      status: 200,
      body: {
        items: [
          {
            id: "g1",
            gate_type: "api_tests",
            status: gateStatus,
            blocking: true,
            blockers_count: gateStatus === "fail" ? 2 : 0,
            created_at: "2026-11-12T10:00:00.000Z",
          },
        ],
      },
    },
    [`GET ${BASE}/traceability`]: {
      status: 200,
      body: {
        rows: [traceRow("REQ-1", impl)],
        totals: { requirements: 1, implemented: impl === "implemented" ? 1 : 0 },
      },
    },
    [`GET ${BASE}/spec`]: {
      status: 200,
      body: {
        markdown: "",
        version: 1,
        requirements_count: 1,
        conflicts: [],
        ambiguities: [],
        sources: [],
      },
    },
  };
}

function renderPage(r: Run) {
  const store = createExecutionStore(PROJECT);
  executionActions.hydrate(store, { run: r, tasks: [] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/delivery", element: <DeliveryPage /> }],
    {
      initialEntries: [`/projects/${PROJECT}/delivery`],
    },
  );
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={store}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
}

describe("delivery", () => {
  it("is production-ready only on the backend's completed verdict", async () => {
    stubApi(routes("completed", "pass", "implemented"));
    renderPage(run("completed"));
    const verdict = await screen.findByRole("region", { name: "Production-ready" });
    expect(
      within(verdict).getByText("The run completed and every blocking gate passed."),
    ).toBeInTheDocument();
    const features = await screen.findByRole("region", { name: "Implemented features" });
    expect(await within(features).findByText("Feature REQ-1")).toBeInTheDocument();
  });

  it("lists why a failed run is not ready, from its gates and requirements", async () => {
    stubApi(routes("failed", "fail", "not_implemented"));
    renderPage(run("failed", "gates_failed"));
    const verdict = await screen.findByRole("region", { name: "Not production-ready" });
    expect(within(verdict).getByText("Run #1 failed: gates failed.")).toBeInTheDocument();
    expect(
      await within(verdict).findByText("The api tests gate failed (2 blocking findings)."),
    ).toBeInTheDocument();
    expect(
      await within(verdict).findByText("1 must-have requirement is not implemented."),
    ).toBeInTheDocument();
  });

  it("offers the traceability matrix as CSV and says which downloads are not served yet", async () => {
    stubApi(routes("completed", "pass", "implemented"));
    renderPage(run("completed"));
    const downloads = await screen.findByRole("region", { name: "Downloads" });
    expect(within(downloads).getByRole("link", { name: /traceability matrix/ })).toHaveAttribute(
      "href",
      `/api/v1/projects/${PROJECT}/traceability?format=csv`,
    );
    // The ZIP export is not in the live catalog yet: no button that would fail.
    expect(within(downloads).getByText(/Arrives in P4/)).toBeInTheDocument();
    expect(within(downloads).queryByRole("button", { name: /Create ZIP/ })).not.toBeInTheDocument();
  });
});
