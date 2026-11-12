import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { ProjectPage } from "@/features/projects/ProjectPages";
import { problem, stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";
import { WithSession } from "@/test/session";
import { TEST_ORG } from "@/test/session-value";

const PROJECT = "01a1a7f7-1111-7000-8000-0000000000e1";
const BASE = `/api/v1/projects/${PROJECT}`;

function user(id: string, name: string) {
  return { id, display_name: name, email: `${name.toLowerCase()}@example.test` };
}

const DOCUMENT = {
  id: "d1",
  filename: "PRD_v3.pdf",
  media_type: "application/pdf",
  doc_kind: "prd",
  size_bytes: 2048,
  status: "ingested",
  page_count: 4,
  token_count: 900,
  language: "en",
  metadata: {},
  injection_scan: { verdict: "critical", critical_chunks: 2, warning_chunks: 0, redactions: 0 },
  duplicate_of_id: null,
  supersedes_id: null,
  error: null,
  uploaded_by: null,
  created_at: "2026-11-12T09:00:00.000Z",
  ingested_at: "2026-11-12T09:01:00.000Z",
};

function routes(role: string, membersServed = true) {
  return {
    ...catalogRoute(
      membersServed
        ? [
            "GET /api/v1/projects/{project_id}/members",
            "PUT /api/v1/projects/{project_id}/members/{user_id}",
            "DELETE /api/v1/projects/{project_id}/members/{user_id}",
          ]
        : [],
    ),
    [`GET ${BASE}`]: {
      status: 200,
      body: {
        id: PROJECT,
        name: "Shopfront",
        mode: "build",
        visibility: "organization",
        my_role: role,
        status: "created",
        description: null,
      },
    },
    [`GET ${BASE}/documents`]: { status: 200, body: { items: [DOCUMENT], next_cursor: null } },
    [`GET ${BASE}/budget`]: problem(404, "not_found", "Not found"),
    [`GET ${BASE}/cost`]: problem(404, "not_found", "Not found"),
    [`GET ${BASE}/members`]: {
      status: 200,
      body: {
        items: [
          { user: user("u1", "Ada"), role: "maintainer", implicit: true },
          { user: user("u2", "Grace"), role: "editor", implicit: false },
        ],
      },
    },
    [`GET /api/v1/orgs/${TEST_ORG}/members`]: {
      status: 200,
      body: {
        items: [
          { user: user("u1", "Ada"), role: "owner", joined_at: "2026-11-01T00:00:00.000Z" },
          { user: user("u2", "Grace"), role: "member", joined_at: "2026-11-01T00:00:00.000Z" },
          { user: user("u3", "Linus"), role: "member", joined_at: "2026-11-01T00:00:00.000Z" },
        ],
        next_cursor: null,
      },
    },
    [`PUT ${BASE}/members/u3`]: {
      status: 200,
      body: { user: user("u3", "Linus"), role: "viewer", implicit: false },
    },
  };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter([{ path: "/projects/:projectId", element: <ProjectPage /> }], {
    initialEntries: [`/projects/${PROJECT}`],
  });
  render(
    <QueryClientProvider client={client}>
      <WithSession role="owner">
        <StaticExecutionProvider store={createExecutionStore(PROJECT)}>
          <RouterProvider router={router} />
        </StaticExecutionProvider>
      </WithSession>
    </QueryClientProvider>,
  );
}

describe("project overview", () => {
  it("shows each document's real ingestion state and scan flag, linked to its review", async () => {
    stubApi(routes("viewer"));
    renderPage();
    const link = await screen.findByRole("link", { name: "PRD_v3.pdf" });
    expect(link).toHaveAttribute("href", `/projects/${PROJECT}/documents/d1`);
    const row = link.closest("li");
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText("Ingested")).toBeInTheDocument();
    expect(within(row as HTMLElement).getByText("2 quarantined at scan")).toBeInTheDocument();
  });

  it("lets a maintainer add an organization member with a role", async () => {
    const requests = stubApi(routes("maintainer"));
    renderPage();
    const people = await screen.findByRole("region", { name: "People" });
    expect(await within(people).findByText("Maintainer · organization admin")).toBeInTheDocument();
    // Only people without access are offered.
    const choose = await within(people).findByRole("combobox", { name: /Add a person/ });
    await waitFor(() => {
      expect(within(choose).getAllByRole("option")).toHaveLength(2);
    });
    fireEvent.change(choose, { target: { value: "u3" } });
    fireEvent.change(within(people).getByRole("combobox", { name: "Role" }), {
      target: { value: "viewer" },
    });
    fireEvent.click(within(people).getByRole("button", { name: /Add/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PUT")).toBe(true);
    });
    const put = requests.find((r) => r.method === "PUT");
    expect(put?.path).toBe(`${BASE}/members/u3`);
    expect(JSON.parse(put?.body ?? "{}")).toEqual({ role: "viewer" });
  });

  it("shows people read-only to non-maintainers and hides the card when not served", async () => {
    stubApi(routes("editor"));
    renderPage();
    const people = await screen.findByRole("region", { name: "People" });
    expect(await within(people).findByText("Editor")).toBeInTheDocument();
    expect(within(people).queryByRole("combobox")).not.toBeInTheDocument();
  });

  it("has no people card while the endpoint is not served", async () => {
    const requests = stubApi(routes("maintainer", false));
    renderPage();
    await screen.findByRole("link", { name: "PRD_v3.pdf" });
    await waitFor(() => {
      expect(requests.some((r) => r.path === "/api/v1/openapi.json")).toBe(true);
    });
    // Let the catalog response settle before checking that nothing was asked for.
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByRole("region", { name: "People" })).not.toBeInTheDocument();
    expect(requests.some((r) => r.path === `${BASE}/members`)).toBe(false);
  });
});
