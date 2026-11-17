import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import type { Scope, ScopeItem } from "@/features/scope/queries";
import { ScopePage } from "@/features/scope/ScopePage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const SCOPE_ID = "01a1a7f7-5555-7000-8000-000000000005";
const OPS = [
  "GET /api/v1/projects/{project_id}/scope",
  "POST /api/v1/projects/{project_id}/scope/propose",
  "POST /api/v1/projects/{project_id}/scope/{scope_id}/approve",
  "POST /api/v1/projects/{project_id}/execute",
];

function item(id: string, extra: Partial<ScopeItem>): ScopeItem {
  return {
    id,
    position: 1,
    module_key: "catalog",
    title: id,
    story: "",
    description: "",
    roles: [],
    acceptance: [],
    tier: "standard",
    priority: "should",
    size: "M",
    rationale: "",
    sources: 0,
    selected: false,
    release_no: 2,
    requirement_id: null,
    ...extra,
  };
}

// The API's defaults: the PRD's own feature is selected, what the platform adds is not.
const BROWSE = item("f1", {
  position: 1,
  title: "Browse products",
  story: "As a customer, I want to browse the products so that I can choose what to order.",
  acceptance: ["Products show a photo and a price", "Products can be filtered by category"],
  roles: ["Customer"],
  tier: "prd",
  priority: "must",
  rationale: "The PRD lists the product catalogue first.",
  sources: 2,
  selected: true,
  release_no: 1,
});
const REVIEWS = item("f2", {
  position: 2,
  title: "Product reviews",
  tier: "extra",
  priority: "could",
  size: "L",
  release_no: 3,
});
const INVOICES = item("f3", {
  position: 3,
  module_key: "billing",
  title: "Invoices",
  priority: "must",
  size: "S",
});
const REFUNDS = item("f4", { position: 4, module_key: "billing", title: "Refunds", release_no: 3 });

const EMPTY: Scope = {
  id: null,
  version: null,
  status: null,
  domain: null,
  summary: null,
  roles: [],
  modules: [],
  error: null,
  cost_usd: null,
  approved_at: null,
  created_at: null,
  items: [],
  releases: {},
};
const PROPOSING: Scope = {
  ...EMPTY,
  id: SCOPE_ID,
  version: 1,
  status: "proposing",
  created_at: "2026-11-17T10:00:00.000Z",
};
const PROPOSED: Scope = {
  ...PROPOSING,
  status: "proposed",
  domain: "Online shop for a bakery",
  summary: "Customers order baked goods for pickup; staff keep the catalogue and orders.",
  roles: [
    { name: "Customer", description: "Orders baked goods" },
    { name: "Staff", description: "Runs the shop" },
  ],
  modules: [
    { key: "catalog", name: "Catalog", purpose: "Products customers browse" },
    { key: "billing", name: "Billing", purpose: "Invoices and refunds" },
  ],
  cost_usd: "0.412000",
  items: [BROWSE, REVIEWS, INVOICES, REFUNDS],
  releases: { "1": { features: 1, tasks: 2, cost_usd: 2.5 } },
};
const APPROVED: Scope = {
  ...PROPOSED,
  status: "approved",
  approved_at: "2026-11-17T10:30:00.000Z",
  items: [
    { ...BROWSE, requirement_id: "r1" },
    REVIEWS,
    { ...INVOICES, selected: true, release_no: 1, requirement_id: "r3" },
    { ...REFUNDS, selected: true, priority: "could", requirement_id: "r4" },
  ],
  releases: {
    "1": { features: 2, tasks: 3, cost_usd: 3.5 },
    "3": { features: 1, tasks: 2, cost_usd: 2.5 },
  },
};

type Routes = Parameters<typeof stubApi>[0];

function routes(extra: Routes, role = "editor"): Routes {
  return {
    ...catalogRoute(OPS),
    [`GET ${BASE}`]: {
      status: 200,
      body: { id: PROJECT, name: "Bakery", my_role: role, status: "created" },
    },
    ...extra,
  };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [
      { path: "/projects/:projectId/scope", element: <ScopePage /> },
      { path: "/projects/:projectId/office", element: <p>Office page</p> },
    ],
    { initialEntries: [`/projects/${PROJECT}/scope`] },
  );
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={createExecutionStore(PROJECT)}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
}

describe("product scope", () => {
  it("starts the analysis from the empty state and shows its progress", async () => {
    let proposing = false;
    const requests = stubApi(
      routes({
        [`GET ${BASE}/scope`]: () => ({ status: 200, body: proposing ? PROPOSING : EMPTY }),
        [`POST ${BASE}/scope/propose`]: () => {
          proposing = true;
          return { status: 202, body: PROPOSING };
        },
      }),
    );
    renderPage();

    expect(await screen.findByText("No product scope yet")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Analyse product" }));
    expect(
      await screen.findByText("Reading the PRD and proposing the product…"),
    ).toBeInTheDocument();
    expect(
      requests.filter((r) => r.method === "POST" && r.path === `${BASE}/scope/propose`),
    ).toHaveLength(1);
  });

  it("explains why a proposal failed and tries again", async () => {
    let retried = false;
    stubApi(
      routes({
        [`GET ${BASE}/scope`]: () => ({
          status: 200,
          body: retried ? PROPOSING : { ...PROPOSING, status: "failed", error: "no_input" },
        }),
        [`POST ${BASE}/scope/propose`]: () => {
          retried = true;
          return { status: 202, body: { ...PROPOSING, version: 2 } };
        },
      }),
    );
    renderPage();

    expect(await screen.findByText(/no ingested documents and no description/)).toBeInTheDocument();
    expect(screen.getByText("no_input")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(
      await screen.findByText("Reading the PRD and proposing the product…"),
    ).toBeInTheDocument();
  });

  it("selects a module, changes a release and approves every feature's choice", async () => {
    let approved = false;
    const requests = stubApi(
      routes({
        [`GET ${BASE}/scope`]: () => ({ status: 200, body: approved ? APPROVED : PROPOSED }),
        [`POST ${BASE}/scope/${SCOPE_ID}/approve`]: () => {
          approved = true;
          return { status: 200, body: APPROVED };
        },
      }),
    );
    renderPage();

    expect(
      await screen.findByRole("heading", { name: "Online shop for a bakery" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Staff")).toBeInTheDocument();
    const billing = screen.getByRole("checkbox", { name: "All features in Billing" });
    await waitFor(() => {
      expect(billing).toBeEnabled();
    });
    // Nothing beyond the PRD starts selected.
    expect(screen.getByRole("checkbox", { name: "Browse products" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Product reviews" })).not.toBeChecked();
    expect(billing).not.toBeChecked();

    fireEvent.click(billing);
    expect(screen.getByRole("checkbox", { name: "Invoices" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Refunds" })).toBeChecked();
    expect(billing).toBeChecked();
    fireEvent.change(screen.getByRole("combobox", { name: "Release of Invoices" }), {
      target: { value: "1" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "Priority of Refunds" }), {
      target: { value: "could" },
    });

    // Release 1: Browse products (M) and Invoices (S); release 3: Refunds (M).
    const summary = screen.getByRole("region", { name: "Selection summary" });
    expect(within(summary).getByText("2 features · ~3 tasks · ~$3.50")).toBeInTheDocument();
    expect(within(summary).getByText("1 feature · ~2 tasks · ~$2.50")).toBeInTheDocument();
    expect(within(summary).getByText("3 features · ~5 tasks · ~$6.00")).toBeInTheDocument();

    fireEvent.click(within(summary).getByRole("button", { name: "Approve scope" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve scope" });
    expect(
      within(dialog).getByText(/1 feature left out stays in this proposal/),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Approve 3 features" }));

    const isApproval = (r: { method: string; path: string }) =>
      r.method === "POST" && r.path === `${BASE}/scope/${SCOPE_ID}/approve`;
    await waitFor(() => {
      expect(requests.some(isApproval)).toBe(true);
    });
    expect(JSON.parse(requests.find(isApproval)?.body ?? "{}")).toEqual({
      items: [
        { id: "f1", selected: true, priority: "must", release_no: 1 },
        { id: "f2", selected: false, priority: "could", release_no: 3 },
        { id: "f3", selected: true, priority: "must", release_no: 1 },
        { id: "f4", selected: true, priority: "could", release_no: 3 },
      ],
    });
    expect(
      await screen.findByRole("button", { name: "Build MVP (release 1)" }),
    ).toBeInTheDocument();
  });

  it("builds the MVP of an approved scope and opens the office", async () => {
    const requests = stubApi(
      routes({
        [`GET ${BASE}/scope`]: { status: 200, body: APPROVED },
        [`POST ${BASE}/execute`]: {
          status: 202,
          body: { id: "run-5", run_no: 5, kind: "build", status: "queued" },
        },
      }),
    );
    renderPage();

    const build = await screen.findByRole("button", { name: "Build MVP (release 1)" });
    expect(screen.getByRole("button", { name: "Build release 3" })).toBeInTheDocument();
    // Release totals come from what the API stored.
    expect(screen.getByText("2 features · ~3 tasks · ~$3.50")).toBeInTheDocument();
    await waitFor(() => {
      expect(build).toBeEnabled();
    });
    fireEvent.click(build);
    const dialog = await screen.findByRole("dialog", { name: "Build MVP (release 1)" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Start build" }));

    expect(await screen.findByText("Office page")).toBeInTheDocument();
    const post = requests.find((r) => r.method === "POST" && r.path === `${BASE}/execute`);
    expect(post?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(JSON.parse(post?.body ?? "{}")).toMatchObject({
      plan_run_id: null,
      prompt: null,
      options: { release: 1 },
    });
  });

  it("filters by tier and search, and shows a feature's details", async () => {
    stubApi(routes({ [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED } }));
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Details of Browse products" }));
    expect(screen.getByText("Products can be filtered by category")).toBeInTheDocument();
    expect(screen.getByText("Cites 2 PRD passages")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("radio", { name: /Standard/ }));
    await waitFor(() => {
      expect(screen.queryByRole("checkbox", { name: "Browse products" })).not.toBeInTheDocument();
    });
    expect(
      screen.getByRole("checkbox", { name: "All shown features in Billing" }),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox", { name: "Search features" }), {
      target: { value: "refund" },
    });
    await waitFor(() => {
      expect(screen.queryByRole("checkbox", { name: "Invoices" })).not.toBeInTheDocument();
    });
    expect(screen.getByRole("checkbox", { name: "Refunds" })).toBeInTheDocument();
  });

  it("shows a viewer the proposal without letting them change it", async () => {
    stubApi(routes({ [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED } }, "viewer"));
    renderPage();

    expect(await screen.findByText(/Only project editors and maintainers/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Browse products" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Approve scope" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Propose again" })).not.toBeInTheDocument();
  });

  it("names the endpoint when the scope is not served", async () => {
    stubApi(routes({ ...catalogRoute([]) }));
    renderPage();

    expect(
      await screen.findByText("The product scope is not served by the API yet"),
    ).toBeInTheDocument();
  });
});
