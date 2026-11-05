import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { ProjectAnalyticsPage } from "@/features/analytics/ProjectAnalyticsPage";
import { ArchitecturePage } from "@/features/architecture/ArchitecturePage";
import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { FilesPage } from "@/features/files/FilesPage";
import { VersionsPage } from "@/features/versions/VersionsPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

// Monaco needs a real browser; the file tree and states are what these tests cover.
vi.mock("@/features/files/CodeEditor", () => ({ CodeEditor: () => null, default: () => null }));

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const PROJECT_BODY = { id: PROJECT, name: "Shopfront", my_role: "editor", status: "developing" };

function renderPage(path: string, element: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter([{ path: "/projects/:projectId/:view", element }], {
    initialEntries: [`/projects/${PROJECT}/${path}`],
  });
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={createExecutionStore(PROJECT)}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
}

const NOT_SERVED = { ...catalogRoute([]), [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY } };

describe("spec-only workspace pages", () => {
  it("files: names the missing tree endpoint instead of showing a fake explorer", async () => {
    stubApi(NOT_SERVED);
    renderPage("files", <FilesPage />);
    expect(
      await screen.findByText("The project file explorer is not served by the API yet"),
    ).toBeInTheDocument();
  });

  it("architecture: names the missing document endpoint", async () => {
    stubApi(NOT_SERVED);
    renderPage("architecture", <ArchitecturePage />);
    expect(
      await screen.findByText("The architecture document is not served by the API yet"),
    ).toBeInTheDocument();
  });

  it("versions: export says when it arrives instead of offering a dead download", async () => {
    stubApi(NOT_SERVED);
    renderPage("versions", <VersionsPage />);
    expect(
      await screen.findByText("Source ZIP export is not served by the API yet"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Download ZIP/ })).not.toBeInTheDocument();
  });

  it("files: loads the real tree when the endpoint is served", async () => {
    stubApi({
      ...catalogRoute(["GET /api/v1/projects/{project_id}/files"]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/runs`]: { status: 200, body: { items: [] } },
      [`GET ${BASE}/files`]: {
        status: 200,
        body: {
          ref: "head",
          commit_sha: "4be1",
          path: "",
          entries: [
            { path: "backend", type: "dir" },
            {
              path: "README.md",
              type: "file",
              size: 120,
              language: "markdown",
              flags: { generated: true },
            },
          ],
          truncated: false,
        },
      },
    });
    renderPage("files", <FilesPage />);
    expect(await screen.findByText("README.md")).toBeInTheDocument();
    expect(screen.getByText("backend")).toBeInTheDocument();
  });
});

describe("token and cost analytics", () => {
  it("shows spend and tokens from the usage ledger", async () => {
    const totals = {
      calls: 12,
      failed_calls: 0,
      input_tokens: 182330,
      output_tokens: 21877,
      cache_read_input_tokens: 141020,
      cache_write_input_tokens: 18200,
      cost_usd: "0.412000",
      failed_cost_usd: "0.000000",
      cache_hit_ratio: 0.43,
    };
    stubApi({
      ...catalogRoute([
        "GET /api/v1/projects/{project_id}/cost",
        "GET /api/v1/projects/{project_id}/usage",
      ]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/runs`]: { status: 200, body: { items: [] } },
      [`GET ${BASE}/cost`]: {
        status: 200,
        body: {
          spent_usd: "0.412000",
          reserved_usd: "0.000000",
          tokens: { input: 182330, output: 21877, cache_read: 141020, cache_write: 18200 },
          cache: { hit_ratio: 0.43, estimated_savings_usd: "0.120000" },
          failed_requests: { calls: 0, cost_usd: "0.000000" },
          by_model: [],
          by_agent_role: [],
          trend: [],
          budget: {
            limit_usd: null,
            remaining_usd: null,
            policy: "warn",
            warn_threshold_pct: 80,
            last_warned_pct: null,
          },
          estimate: null,
          per_unit: null,
        },
      },
      [`GET ${BASE}/usage`]: {
        status: 200,
        body: { from: null, to: null, group_by: "agent_role", groups: [], totals },
      },
    });
    renderPage("usage", <ProjectAnalyticsPage />);
    expect((await screen.findAllByText("$0.412")).length).toBeGreaterThan(0);
  });
});
