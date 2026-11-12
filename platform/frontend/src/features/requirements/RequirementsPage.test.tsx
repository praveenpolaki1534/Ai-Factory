import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { RequirementsPage } from "@/features/requirements/RequirementsPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "GET /api/v1/projects/{project_id}/requirements",
  "GET /api/v1/projects/{project_id}/requirements/{requirement_id}",
  "PATCH /api/v1/projects/{project_id}/requirements/{requirement_id}",
  "POST /api/v1/projects/{project_id}/requirements",
  "POST /api/v1/projects/{project_id}/requirements/extract",
  "POST /api/v1/projects/{project_id}/requirements/unify",
  "GET /api/v1/projects/{project_id}/spec",
  "GET /api/v1/projects/{project_id}/traceability",
];

function requirement(id: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    req_key: `REQ-${id}`,
    kind: "functional",
    title: `Requirement ${id}`,
    description: "Customers can cancel an order before it ships.",
    priority: "must",
    req_status: "draft",
    impl_status: "not_implemented",
    module_key: null,
    parent_id: null,
    conflict_group_id: null,
    ambiguity_notes: null,
    source_refs: [
      { document_id: "doc-1", chunk_id: "c-1", quote: "Orders can be cancelled until shipping." },
    ],
    impl_evidence: {},
    created_by: "agent",
    version: 1,
    created_at: "2026-11-10T10:00:00.000Z",
    updated_at: "2026-11-10T10:00:00.000Z",
    ...extra,
  };
}

const SPEC = {
  markdown: "# Shop: specification\n\n## Functional requirements\n\n- REQ-1 Requirement 1\n",
  version: 3,
  requirements_count: 2,
  conflicts: [
    {
      conflict_group_id: "g1",
      requirements: [{ id: "2", req_key: "REQ-2", title: "Requirement 2" }],
    },
  ],
  ambiguities: [],
  sources: [{ document_id: "doc-1", filename: "PRD.pdf", doc_kind: "prd" }],
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/requirements", element: <RequirementsPage /> }],
    {
      initialEntries: [`/projects/${PROJECT}/requirements`],
    },
  );
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

function routes(extra: Record<string, unknown> = {}) {
  return {
    ...catalogRoute(OPS),
    [`GET ${BASE}`]: { status: 200, body: { id: PROJECT, name: "Shop", my_role: "editor" } },
    [`GET ${BASE}/spec`]: { status: 200, body: SPEC },
    [`GET ${BASE}/requirements`]: {
      status: 200,
      body: {
        items: [
          requirement("1"),
          requirement("2", { req_status: "conflicting", conflict_group_id: "g1" }),
        ],
        next_cursor: null,
      },
    },
    ...extra,
  } as Parameters<typeof stubApi>[0];
}

describe("requirements", () => {
  it("lists requirements with the spec's review counts and confirms one", async () => {
    const requests = stubApi(
      routes({
        [`GET ${BASE}/requirements/1`]: {
          status: 200,
          body: { ...requirement("1"), children: [], links: [] },
        },
        [`PATCH ${BASE}/requirements/1`]: {
          status: 200,
          body: requirement("1", { req_status: "confirmed", version: 2 }),
        },
      }),
    );
    renderPage();
    expect(
      await screen.findByText("2 requirements, 1 conflicts and 0 ambiguities to review."),
    ).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Requirement 1" }));
    const panel = await screen.findByRole("complementary", { name: "Requirement details" });
    expect(
      await within(panel).findByText("“Orders can be cancelled until shipping.”"),
    ).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: /Confirm/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PATCH")).toBe(true);
    });
    const sent = requests.find((r) => r.method === "PATCH");
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({ req_status: "confirmed" });
  });

  it("resolves a conflict by keeping one requirement", async () => {
    const requests = stubApi(
      routes({
        [`GET ${BASE}/requirements/2`]: {
          status: 200,
          body: {
            ...requirement("2", { req_status: "conflicting", conflict_group_id: "g1" }),
            children: [],
            links: [],
          },
        },
        [`PATCH ${BASE}/requirements/2`]: {
          status: 200,
          body: requirement("2", { req_status: "confirmed" }),
        },
      }),
    );
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Requirement 2" }));
    const panel = await screen.findByRole("complementary", { name: "Requirement details" });
    fireEvent.click(await within(panel).findByRole("button", { name: /Keep this one/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PATCH")).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.method === "PATCH")?.body ?? "{}")).toEqual({
      conflict_resolution: { keep_id: "2" },
    });
  });

  it("shows traceability coverage and offers the CSV", async () => {
    stubApi(
      routes({
        [`GET ${BASE}/traceability`]: {
          status: 200,
          body: {
            rows: [
              {
                id: "1",
                req_key: "REQ-1",
                kind: "functional",
                title: "Requirement 1",
                priority: "must",
                req_status: "confirmed",
                impl_status: "implemented",
                sources: ["PRD.pdf"],
                tasks: ["backend.orders"],
                files: ["backend/app/orders.py"],
                endpoints: [],
                tests: ["test_cancel"],
                gates: [],
              },
            ],
            totals: {
              requirements: 1,
              with_implementation: 1,
              with_verification: 1,
              implemented: 1,
            },
          },
        },
      }),
    );
    renderPage();
    fireEvent.click(await screen.findByRole("tab", { name: "Traceability" }));
    expect(
      await screen.findByRole("progressbar", { name: "Implemented (gate evidence)" }),
    ).toHaveAttribute("aria-valuenow", "100");
    expect(screen.getByRole("link", { name: /Download CSV/ })).toHaveAttribute(
      "href",
      `/api/v1/projects/${PROJECT}/traceability?format=csv`,
    );
  });

  it("names the endpoint when requirements are not served", async () => {
    stubApi({
      ...catalogRoute([]),
      [`GET ${BASE}`]: { status: 200, body: { id: PROJECT, name: "Shop", my_role: "editor" } },
    });
    renderPage();
    expect(
      await screen.findByText("Requirements is not served by the API yet"),
    ).toBeInTheDocument();
  });
});
