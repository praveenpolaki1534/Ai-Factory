import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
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

  it("versions: lists the served checkpoints and marks the current one", async () => {
    stubApi({
      ...catalogRoute(["GET /api/v1/projects/{project_id}/versions"]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/versions`]: {
        status: 200,
        body: {
          items: [
            {
              id: "01a1a7f7-2222-7000-8000-000000000002",
              version_no: 2,
              kind: "run_final",
              label: "Run 1 validated",
              description: null,
              git_ref: "aif/cp/2",
              commit_sha: "4be1c0ffee4be1c0ffee4be1c0ffee4be1c0ffee",
              run_id: "01a1a7f7-3333-7000-8000-000000000003",
              run_no: 1,
              parent_version_id: null,
              is_current: true,
              stats: {},
              gate_summary: { compile: "pass" },
              created_by: null,
              created_at: "2026-11-12T10:00:00Z",
            },
          ],
        },
      },
    });
    renderPage("versions", <VersionsPage />);
    expect(await screen.findByText("Run 1 validated")).toBeInTheDocument();
    expect(screen.getByText("Current")).toBeInTheDocument();
    expect(screen.getByText("run #1")).toBeInTheDocument();
    expect(screen.getByText("4be1c0ffee")).toBeInTheDocument();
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

  it("files: without an earlier checkpoint, changes are compared with nothing", async () => {
    const requests = stubApi({
      ...catalogRoute([
        "GET /api/v1/projects/{project_id}/files",
        "GET /api/v1/projects/{project_id}/files/status",
        "GET /api/v1/projects/{project_id}/files/diff",
      ]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/runs`]: { status: 200, body: { items: [] } },
      [`GET ${BASE}/files`]: {
        status: 200,
        body: { ref: "head", commit_sha: "4be1", path: "", entries: [], truncated: false },
      },
      [`GET ${BASE}/files/status`]: {
        status: 200,
        body: {
          ref: "head",
          commit_sha: "4be1",
          base_ref: null,
          base_commit_sha: null,
          items: [{ path: "app/main.py", status: "added" }],
          truncated: false,
        },
      },
      [`GET ${BASE}/files/diff`]: {
        status: 200,
        body: {
          from: { ref: "empty", commit_sha: "4b82" },
          to: { ref: "head", commit_sha: "4be1" },
          format: "structured",
          stats: { files_changed: 1, insertions: 1, deletions: 0 },
          files: [],
          patch: null,
          truncated: false,
        },
      },
    });
    renderPage("files", <FilesPage />);
    fireEvent.click(await screen.findByRole("tab", { name: /Changes/ }));
    expect(
      await screen.findByText("1 file; no earlier checkpoint to compare with"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View all" }));
    await screen.findByText("No differences between these refs.");
    const diff = requests.find((r) => r.path === `${BASE}/files/diff`);
    // `baseline` exists only for imported projects: a built project is compared with nothing.
    expect(new URLSearchParams(diff?.search).get("from")).toBe("empty");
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

describe("architecture page with the served shapes", () => {
  it("renders the current document and the module map by module_key", async () => {
    stubApi({
      ...catalogRoute([
        "GET /api/v1/projects/{project_id}/architecture",
        "GET /api/v1/projects/{project_id}/modules",
      ]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/architecture`]: {
        status: 200,
        body: {
          id: "a1",
          version: 2,
          status: "approved",
          summary: "A modular monolith with a React client.",
          markdown: "# Architecture\n\n## Components\n\nThe API serves the client.\n",
          components: [],
          decisions: [],
          data_model: {},
          stack: {},
          approved_at: "2026-11-12T10:00:00.000Z",
          created_at: "2026-11-12T09:00:00.000Z",
        },
      },
      [`GET ${BASE}/modules`]: {
        status: 200,
        body: {
          items: [
            {
              id: "m1",
              module_key: "orders",
              name: "Orders",
              kind: "backend",
              owner_role: "architect",
              paths: ["app/orders/"],
              depends_on: [],
              requirements: [],
              description: null,
              status: "planned",
            },
            {
              id: "m2",
              module_key: "billing",
              name: "Billing",
              kind: "backend",
              owner_role: null,
              paths: [],
              depends_on: [],
              requirements: [],
              description: null,
              status: "in_progress",
            },
          ],
        },
      },
    });
    renderPage("architecture", <ArchitecturePage />);
    expect(
      await screen.findByRole("article", { name: "Architecture version 2" }),
    ).toBeInTheDocument();
    expect(screen.getByText("A modular monolith with a React client.")).toBeInTheDocument();
    expect(await screen.findByText("orders")).toBeInTheDocument();
    expect(screen.getByText("billing")).toBeInTheDocument();
    expect(screen.getByText("Unassigned")).toBeInTheDocument();
    expect(screen.getByText("In progress")).toBeInTheDocument();
  });
});
