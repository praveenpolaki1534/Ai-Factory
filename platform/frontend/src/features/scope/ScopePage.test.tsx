import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useToasts } from "@/components/toast-store";
import type { Brand, Palette, StyleInfo, StylePreviews, ThemeInfo } from "@/features/brand/queries";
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
  "POST /api/v1/projects/{project_id}/scope/{scope_id}/releases",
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
  built_through: 0,
  max_phase_features: 25,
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

function renderPage(layout: "board" | "list" = "board") {
  window.localStorage.setItem("aifp.scope.layout", layout);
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
  beforeEach(() => {
    window.localStorage.removeItem("aifp.scope.layout");
  });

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
    renderPage("list");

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
    fireEvent.change(screen.getByRole("combobox", { name: "Phase of Invoices" }), {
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

    fireEvent.click(within(summary).getByRole("button", { name: "Approve and build" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve scope" });
    expect(
      within(dialog).getByText(/1 feature left out stays in this proposal/),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Start building Phase 1/ }));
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
      await screen.findByRole("button", { name: "Build the MVP (phase 1)" }),
    ).toBeInTheDocument();
  });

  it("approves the first scope and builds phase 1 from it, in one step", async () => {
    let approved = false;
    const requests = stubApi(
      routes({
        [`GET ${BASE}/scope`]: () => ({ status: 200, body: approved ? APPROVED : PROPOSED }),
        [`POST ${BASE}/scope/${SCOPE_ID}/approve`]: () => {
          approved = true;
          return { status: 200, body: APPROVED };
        },
        [`POST ${BASE}/execute`]: {
          status: 202,
          body: { id: "run-1", run_no: 1, kind: "build", status: "queued" },
        },
      }),
    );
    renderPage("list");

    const summary = await screen.findByRole("region", { name: "Selection summary" });
    fireEvent.click(within(summary).getByRole("button", { name: "Approve and build" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve scope" });
    expect(within(dialog).getByRole("checkbox", { name: /Start building Phase 1/ })).toBeChecked();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Approve and build Phase 1 (MVP)" }),
    );

    expect(await screen.findByText("Office page")).toBeInTheDocument();
    const approval = requests.findIndex(
      (r) => r.method === "POST" && r.path === `${BASE}/scope/${SCOPE_ID}/approve`,
    );
    const build = requests.findIndex((r) => r.method === "POST" && r.path === `${BASE}/execute`);
    expect(approval).toBeGreaterThanOrEqual(0);
    expect(build).toBeGreaterThan(approval); // development starts from the approved scope
    expect(JSON.parse(requests[build]?.body ?? "{}")).toMatchObject({
      prompt: null,
      options: { release: 1 },
    });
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

    const build = await screen.findByRole("button", { name: "Build the MVP (phase 1)" });
    expect(screen.getByRole("button", { name: "Build phase 3" })).toBeInTheDocument();
    // Release totals come from what the API stored.
    const mvp = screen.getByRole("region", { name: "Phase 1 (MVP)" });
    expect(within(mvp).getByText("2 features · ~3 tasks · ~$3.50")).toBeInTheDocument();
    await waitFor(() => {
      expect(build).toBeEnabled();
    });
    fireEvent.click(build);
    const dialog = await screen.findByRole("dialog", { name: "Build the MVP (phase 1)" });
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

  it("marks a built phase as built with its demo, and offers a stopped one a fresh start", async () => {
    stubApi({
      ...routes({
        [`GET ${BASE}/scope`]: { status: 200, body: APPROVED },
        [`GET ${BASE}/runs`]: {
          status: 200,
          body: {
            items: [
              { id: "run-2", run_no: 2, kind: "build", release: 3, status: "failed", summary: {} },
              {
                id: "run-1",
                run_no: 1,
                kind: "build",
                release: 1,
                status: "completed",
                completed_at: "2026-11-20T00:33:06Z",
                summary: {},
              },
            ],
          },
        },
      }),
      ...catalogRoute([...OPS, "GET /api/v1/projects/{project_id}/runs"]),
    });
    renderPage();

    const built = await screen.findByTestId("phase-1-built");
    expect(within(built).getByText(/^Built on /)).toBeInTheDocument();
    expect(
      within(built).getByRole("link", { name: /The MVP is built \(run #1\)/ }),
    ).toHaveAttribute("href", `/projects/${PROJECT}/delivery`);
    // A built phase is not offered a second build from here.
    expect(
      screen.queryByRole("button", { name: "Build the MVP (phase 1)" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Build stopped")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Phase 3's build stopped \(run #2\)/ }),
    ).toHaveAttribute("href", `/projects/${PROJECT}/office`);
    expect(screen.getByRole("button", { name: "Build again" })).toBeInTheDocument();
  });

  it("asks which complex features to build in the MVP and approves the answer", async () => {
    const requests = stubApi(
      routes({
        [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED },
        [`POST ${BASE}/scope/${SCOPE_ID}/approve`]: { status: 200, body: APPROVED },
      }),
    );
    renderPage("list");

    const panel = await screen.findByRole("region", {
      name: "Complex features: build now or later?",
    });
    // Product reviews (a large extra the proposal left out) is asked about; small features are not.
    const reviews = within(panel).getByRole("checkbox", {
      name: "Build Product reviews in this phase",
    });
    expect(within(panel).queryByText("Invoices")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(reviews).toBeEnabled();
    });
    expect(reviews).not.toBeChecked();

    fireEvent.click(reviews);
    expect(reviews).toBeChecked();
    // The feature list shows the same choice: selected, in release 1.
    expect(screen.getByRole("checkbox", { name: "Product reviews" })).toBeChecked();
    expect(screen.getByRole("combobox", { name: "Phase of Product reviews" })).toHaveValue("1");
    // This phase: Browse products (M) and Product reviews (L).
    expect(within(panel).getByText("2 features · ~6 tasks · ~$8.50")).toBeInTheDocument();

    // Unticked, it goes back where the proposal had it.
    fireEvent.click(reviews);
    expect(screen.getByRole("checkbox", { name: "Product reviews" })).not.toBeChecked();
    expect(screen.getByRole("combobox", { name: "Phase of Product reviews" })).toHaveValue("3");

    fireEvent.click(reviews);
    const summary = screen.getByRole("region", { name: "Selection summary" });
    fireEvent.click(within(summary).getByRole("button", { name: "Approve and build" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve scope" });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Start building Phase 1/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Approve 2 features" }));
    const isApproval = (r: { method: string; path: string }) =>
      r.method === "POST" && r.path === `${BASE}/scope/${SCOPE_ID}/approve`;
    await waitFor(() => {
      expect(requests.some(isApproval)).toBe(true);
    });
    const body = JSON.parse(requests.find(isApproval)?.body ?? "{}") as { items: unknown[] };
    expect(body.items).toContainEqual({
      id: "f2",
      selected: true,
      priority: "could",
      release_no: 1,
    });
  });

  it("moves a complex feature into the next phase of an approved scope", async () => {
    const built = { ...APPROVED, built_through: 1 };
    const requests = stubApi(
      routes({
        [`GET ${BASE}/scope`]: { status: 200, body: built },
        [`POST ${BASE}/scope/${SCOPE_ID}/releases`]: { status: 200, body: built },
      }),
    );
    renderPage("list");

    const panel = await screen.findByRole("region", {
      name: "Complex features: build now or later?",
    });
    // Release 1 is built: the phase being decided is release 2.
    expect(within(panel).getByText(/build in this phase \(phase 2\)/)).toBeInTheDocument();
    const reviews = within(panel).getByRole("checkbox", {
      name: "Build Product reviews in this phase",
    });
    await waitFor(() => {
      expect(reviews).toBeEnabled();
    });
    expect(
      within(panel).queryByRole("button", { name: "Save the phase plan" }),
    ).not.toBeInTheDocument();

    fireEvent.click(reviews);
    expect(within(panel).getByText("1 change not saved yet.")).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: "Save the phase plan" }));

    const isPlan = (r: { method: string; path: string }) =>
      r.method === "POST" && r.path === `${BASE}/scope/${SCOPE_ID}/releases`;
    await waitFor(() => {
      expect(requests.some(isPlan)).toBe(true);
    });
    expect(JSON.parse(requests.find(isPlan)?.body ?? "{}")).toEqual({
      items: [{ id: "f2", release_no: 2 }],
    });
  });

  it("filters by tier and search, and shows a feature's details", async () => {
    stubApi(routes({ [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED } }));
    renderPage("list");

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
    renderPage("list");

    expect(await screen.findByText(/Only project editors and maintainers/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Browse products" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Approve scope" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Propose again" })).not.toBeInTheDocument();
  });

  it("plans releases on the board: cards move with their menu and details, then approve", async () => {
    const requests = stubApi(
      routes({
        [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED },
        [`POST ${BASE}/scope/${SCOPE_ID}/approve`]: { status: 200, body: APPROVED },
      }),
    );
    renderPage();

    const mvp = await screen.findByRole("region", { name: "Phase 1 (MVP)" });
    const notPlanned = screen.getByRole("region", { name: "Not planned" });
    expect(within(mvp).getByRole("button", { name: "Browse products" })).toBeInTheDocument();
    expect(within(notPlanned).getByRole("button", { name: "Invoices" })).toBeInTheDocument();
    expect(within(notPlanned).getByText("Complex")).toBeInTheDocument(); // Product reviews

    // The card's menu: the keyboard and touch way to move a card.
    fireEvent.click(await within(notPlanned).findByRole("button", { name: "Move Invoices" }));
    const menu = await screen.findByRole("dialog", { name: "Move Invoices" });
    fireEvent.click(within(menu).getByRole("button", { name: "Phase 1 (MVP)" }));
    expect(
      within(screen.getByRole("region", { name: "Phase 1 (MVP)" })).getByRole("button", {
        name: "Invoices",
      }),
    ).toBeInTheDocument();

    // A card opens its details, where its release and priority change too.
    fireEvent.click(within(notPlanned).getByRole("button", { name: "Product reviews" }));
    const drawer = await screen.findByRole("dialog", { name: "Product reviews" });
    expect(within(drawer).getByText("Large optional extra")).toBeInTheDocument();
    fireEvent.change(within(drawer).getByRole("combobox", { name: "Phase" }), {
      target: { value: "2" },
    });
    fireEvent.change(within(drawer).getByRole("combobox", { name: "Priority" }), {
      target: { value: "must" },
    });
    fireEvent.click(within(drawer).getByRole("button", { name: "Close" }));
    expect(
      within(screen.getByRole("region", { name: "Phase 2" })).getByRole("button", {
        name: "Product reviews",
      }),
    ).toBeInTheDocument();

    // The bar under the board is one slim row: each column's header already shows its release.
    const summary = screen.getByRole("region", { name: "Selection summary" });
    expect(
      within(summary).queryByRole("list", { name: "Selected features per phase" }),
    ).not.toBeInTheDocument();
    expect(within(summary).getByText("3 features · ~7 tasks · ~$9.50")).toBeInTheDocument();
    fireEvent.click(within(summary).getByRole("button", { name: "Approve and build" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve scope" });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /Start building Phase 1/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Approve 3 features" }));
    const isApproval = (r: { method: string; path: string }) =>
      r.method === "POST" && r.path === `${BASE}/scope/${SCOPE_ID}/approve`;
    await waitFor(() => {
      expect(requests.some(isApproval)).toBe(true);
    });
    expect(JSON.parse(requests.find(isApproval)?.body ?? "{}")).toEqual({
      items: [
        { id: "f1", selected: true, priority: "must", release_no: 1 },
        { id: "f2", selected: true, priority: "must", release_no: 2 },
        { id: "f3", selected: true, priority: "must", release_no: 1 },
        { id: "f4", selected: false, priority: "should", release_no: 3 },
      ],
    });
  });

  it("checks a requested feature against the scope and adds it to the one it belongs to", async () => {
    let extended = false;
    const sorted = "Products can be sorted by price";
    const requests = stubApi({
      ...routes({
        [`GET ${BASE}/scope`]: () => ({
          status: 200,
          body: extended
            ? {
                ...PROPOSED,
                items: [
                  { ...BROWSE, acceptance: [...BROWSE.acceptance, sorted] },
                  REVIEWS,
                  INVOICES,
                  REFUNDS,
                ],
              }
            : PROPOSED,
        }),
        [`POST ${BASE}/scope/${SCOPE_ID}/requests`]: {
          status: 202,
          body: { id: 7, status: "checking", text: "Customers sort products by price" },
        },
        [`GET ${BASE}/scope/requests/7`]: () => {
          extended = true;
          return {
            status: 200,
            body: {
              id: 7,
              status: "done",
              text: "Customers sort products by price",
              action: "extended",
              reason: "Sorting belongs to browsing the products.",
              item_id: "f1",
              title: "Browse products",
              module_key: "catalog",
              release_no: 1,
              selected_now: false,
              added_acceptance: [sorted],
            },
          };
        },
      }),
      ...catalogRoute([
        ...OPS,
        "POST /api/v1/projects/{project_id}/scope/{scope_id}/requests",
        "GET /api/v1/projects/{project_id}/scope/requests/{request_id}",
      ]),
    });
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Add a feature" }));
    const panel = screen.getByRole("region", { name: "Add a feature" });
    fireEvent.change(within(panel).getByRole("textbox", { name: "What should the product do?" }), {
      target: { value: "  Customers sort products by price " },
    });
    // A built release would not be offered; before approval every release is.
    expect(
      within(within(panel).getByRole("combobox", { name: "Phase" })).getAllByRole("option"),
    ).toHaveLength(10);
    fireEvent.click(within(panel).getByRole("button", { name: "Check and add" }));

    expect(await within(panel).findByText("Added to an existing feature")).toBeInTheDocument();
    expect(
      within(panel).getByText("Browse products now also does this (Phase 1 (MVP))."),
    ).toBeInTheDocument();
    expect(within(panel).getByRole("listitem")).toHaveTextContent(sorted);
    expect(
      within(panel).getByText("Sorting belongs to browsing the products."),
    ).toBeInTheDocument();
    const sent = requests.find(
      (r) => r.method === "POST" && r.path === `${BASE}/scope/${SCOPE_ID}/requests`,
    );
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({
      text: "Customers sort products by price",
      release_no: null,
    });
    // The scope is read again, and "Show it" opens the feature with its new criterion.
    fireEvent.click(within(panel).getByRole("button", { name: "Show it" }));
    const drawer = await screen.findByRole("dialog", { name: "Browse products" });
    expect(await within(drawer).findByText(sorted)).toBeInTheDocument();

    fireEvent.click(within(panel).getByRole("button", { name: "Ask for another feature" }));
    expect(within(panel).getByRole("textbox", { name: "What should the product do?" })).toHaveValue(
      "",
    );
  });

  it("does not offer feature requests to a viewer", async () => {
    stubApi({
      ...routes({ [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED } }, "viewer"),
      ...catalogRoute([...OPS, "POST /api/v1/projects/{project_id}/scope/{scope_id}/requests"]),
    });
    renderPage();
    await screen.findByRole("region", { name: "Phase 1 (MVP)" });
    expect(screen.queryByRole("button", { name: "Add a feature" })).not.toBeInTheDocument();
  });

  it("moves a card by dragging it onto another release", async () => {
    stubApi(routes({ [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED } }));
    renderPage();

    const notPlanned = await screen.findByRole("region", { name: "Not planned" });
    await within(notPlanned).findByRole("button", { name: "Move Refunds" }); // editable now
    const card = within(notPlanned).getByRole("button", { name: "Refunds" }).closest("li");
    if (!card) throw new Error("the card is a list item");
    const release2 = screen.getByRole("region", { name: "Phase 2" });
    const dataTransfer = { setData: vi.fn(), effectAllowed: "", dropEffect: "" };
    fireEvent.dragStart(card, { dataTransfer });
    fireEvent.dragOver(release2, { dataTransfer });
    fireEvent.drop(release2, { dataTransfer });
    expect(dataTransfer.setData).toHaveBeenCalledWith("text/plain", "f4");
    expect(within(release2).getByRole("button", { name: "Refunds" })).toBeInTheDocument();
    expect(within(notPlanned).queryByRole("button", { name: "Refunds" })).not.toBeInTheDocument();
  });

  it("plans the open releases of an approved scope on the board, then saves", async () => {
    const built = { ...APPROVED, built_through: 1 };
    const requests = stubApi(
      routes({
        [`GET ${BASE}/scope`]: { status: 200, body: built },
        [`POST ${BASE}/scope/${SCOPE_ID}/releases`]: { status: 200, body: built },
      }),
    );
    renderPage();

    const build3 = await screen.findByRole("button", { name: "Build phase 3" });
    await waitFor(() => {
      expect(build3).toBeEnabled();
    });
    const notPlanned = screen.getByRole("region", { name: "Not planned" });
    fireEvent.click(
      await within(notPlanned).findByRole("button", { name: "Move Product reviews" }),
    );
    // Release 1 is built: its cards stay, and nothing moves into it.
    const mvp = screen.getByRole("region", { name: "Phase 1 (MVP)" });
    expect(
      within(mvp).queryByRole("button", { name: "Move Browse products" }),
    ).not.toBeInTheDocument();
    const menu = await screen.findByRole("dialog", { name: "Move Product reviews" });
    expect(within(menu).getByRole("button", { name: "Phase 1 (MVP)" })).toBeDisabled();
    fireEvent.click(within(menu).getByRole("button", { name: "Phase 2" }));

    expect(screen.getByText(/1 change to the phase plan, not saved yet/)).toBeInTheDocument();
    // A release builds from the saved plan only.
    expect(build3).toBeDisabled();
    expect(build3).toHaveAttribute("title", "Save or undo the phase plan first");
    fireEvent.click(screen.getByRole("button", { name: "Save the phase plan" }));
    const isPlan = (r: { method: string; path: string }) =>
      r.method === "POST" && r.path === `${BASE}/scope/${SCOPE_ID}/releases`;
    await waitFor(() => {
      expect(requests.some(isPlan)).toBe(true);
    });
    expect(JSON.parse(requests.find(isPlan)?.body ?? "{}")).toEqual({
      items: [{ id: "f2", release_no: 2 }],
    });
  });

  it("names the endpoint when the scope is not served", async () => {
    stubApi(routes({ ...catalogRoute([]) }));
    renderPage();

    expect(
      await screen.findByText("The product scope is not served by the API yet"),
    ).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------- the look step (brand served)

const LOOK_OPS = [
  ...OPS,
  "GET /api/v1/projects/{project_id}/brand",
  "PATCH /api/v1/projects/{project_id}/brand",
  "GET /api/v1/projects/{project_id}/brand/styles",
];
const PALETTE: Palette = {
  bg: "#f7f8fa", surface: "#ffffff", surface_2: "#f1f3f7", border: "#e4e7ec",
  border_strong: "#cdd3dd", text: "#111827", text_muted: "#4b5563", text_faint: "#6b7280",
  primary: "#4338ca", primary_hover: "#3730a3", primary_soft: "#eef0fd", on_primary: "#ffffff",
  accent: "#0e7490", sidebar_bg: "#ffffff", sidebar_border: "#e4e7ec", sidebar_text: "#4b5563",
  sidebar_text_strong: "#111827", sidebar_section: "#6b7280", sidebar_hover_bg: "#f3f4f6",
  sidebar_active_bg: "#eef0fd", sidebar_active_text: "#3730a3", hero_from: "#312e81",
  hero_to: "#3730a3", on_hero: "#ffffff",
}; // prettier-ignore

function theme(key: string, name: string): ThemeInfo {
  return {
    key,
    name,
    mood: `${name} mood.`,
    best_for: [],
    heading: { label: "Inter", family: "Inter Variable", serif: false },
    body: { label: "Inter", family: "Inter Variable", serif: false },
    radius: 8,
    default_mode: "light",
    light: PALETTE,
    dark: PALETTE,
  };
}

const BAKERY = theme("bakery", "Warm Bakery");
const THEMES = [BAKERY, theme("indigo", "Indigo Pro"), theme("clinic", "Clinic")];
const STYLES: StyleInfo[] = (
  [
    ["minimalism", "Minimalism"],
    ["bento", "Bento Grid"],
    ["glassmorphism", "Glassmorphism"],
  ] as const
).map(([key, name]) => ({
  key,
  name,
  summary: `${name} surfaces.`,
  suits: "Any product.",
  approximate: false,
}));
const PREVIEWS: StylePreviews = {
  base_css: "",
  styles: STYLES.map((s) => ({ ...s, css: "" })),
};
// The platform's suggestion, not chosen by anyone yet: the step starts from it.
const BRAND: Brand = {
  app_name: "Bakery",
  app_name_set: false,
  tagline: "Order baked goods for pickup.",
  tagline_set: false,
  theme_key: "bakery",
  theme_chosen: false,
  style_key: "minimalism",
  style_chosen: false,
  styles: STYLES,
  suggested: ["bakery", "indigo"],
  domain: "Online shop for a bakery",
  logo: { kind: "monogram", media_type: "image/svg+xml", url: `${BASE}/brand/logo?v=1` },
  ideas: { status: "none", items: [], error: null, cost_usd: null },
  themes: THEMES,
  colors: null,
  effective: BAKERY,
  highlights: ["Ordering", "Catalogue"],
  highlights_set: false,
  references: [],
  font_pairings: [],
  updated_at: null,
};

function lookRoutes(extra: Routes, role = "editor"): Routes {
  return routes(
    {
      ...catalogRoute(LOOK_OPS),
      [`GET ${BASE}/brand`]: { status: 200, body: BRAND },
      [`GET ${BASE}/brand/styles`]: { status: 200, body: PREVIEWS },
      ...extra,
    },
    role,
  );
}

async function openLookStep() {
  const summary = await screen.findByRole("region", { name: "Selection summary" });
  fireEvent.click(within(summary).getByRole("button", { name: /Next: choose the look/ }));
  return screen.findByRole("region", { name: "Look summary" });
}

describe("the look step of a proposed scope", () => {
  beforeEach(() => {
    window.localStorage.removeItem("aifp.scope.layout");
    useToasts.setState({ toasts: [] });
  });

  it("chooses the look on a second step, starting from the suggestion, and goes back", async () => {
    stubApi(lookRoutes({ [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED } }));
    renderPage("list");

    const steps = await screen.findByRole("navigation", { name: "Approval steps" });
    expect(within(steps).getByRole("button", { name: /Features and phases/ })).toHaveAttribute(
      "aria-current",
      "step",
    );
    // Step 1 leads to the look; it does not approve.
    const summary = screen.getByRole("region", { name: "Selection summary" });
    expect(within(summary).queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();

    const bar = await openLookStep();
    expect(within(steps).getByRole("button", { name: /Look and feel/ })).toHaveAttribute(
      "aria-current",
      "step",
    );
    expect(screen.getByRole("heading", { name: "UI style" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Theme" })).toBeInTheDocument();
    // The project's current look is chosen, the platform's suggestion said as such.
    expect(screen.getByRole("radio", { name: /Minimalism/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /Warm Bakery/ })).toBeChecked();
    expect(screen.getByText("Suggested for Online shop for a bakery")).toBeInTheDocument();
    expect(within(bar).getByText("Minimalism, Warm Bakery theme")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("radio", { name: /Bento Grid/ }));
    expect(within(bar).getByText("Bento Grid, Warm Bakery theme")).toBeInTheDocument();

    fireEvent.click(within(bar).getByRole("button", { name: "Back to features" }));
    expect(await screen.findByRole("checkbox", { name: "Browse products" })).toBeInTheDocument();
    // The choice is kept while the person moves between the steps.
    await openLookStep();
    expect(screen.getByRole("radio", { name: /Bento Grid/ })).toBeChecked();
  });

  it("saves the look, then approves, then builds phase 1 in it", async () => {
    let approved = false;
    const requests = stubApi(
      lookRoutes({
        [`GET ${BASE}/scope`]: () => ({ status: 200, body: approved ? APPROVED : PROPOSED }),
        [`PATCH ${BASE}/brand`]: {
          status: 200,
          body: { ...BRAND, theme_key: "clinic", style_key: "bento", theme_chosen: true },
        },
        [`POST ${BASE}/scope/${SCOPE_ID}/approve`]: () => {
          approved = true;
          return { status: 200, body: APPROVED };
        },
        [`POST ${BASE}/execute`]: {
          status: 202,
          body: { id: "run-1", run_no: 1, kind: "build", status: "queued" },
        },
      }),
    );
    renderPage("list");

    const bar = await openLookStep();
    fireEvent.click(screen.getByRole("radio", { name: /Bento Grid/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Clinic/ }));
    fireEvent.click(within(bar).getByRole("button", { name: "Approve and build" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve scope" });
    expect(within(dialog).getByText("Built in Bento Grid, Clinic theme.")).toBeInTheDocument();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Approve and build Phase 1 (MVP)" }),
    );

    expect(await screen.findByText("Office page")).toBeInTheDocument();
    const at = (method: string, path: string) =>
      requests.findIndex((r) => r.method === method && r.path === path);
    const look = at("PATCH", `${BASE}/brand`);
    const approval = at("POST", `${BASE}/scope/${SCOPE_ID}/approve`);
    const build = at("POST", `${BASE}/execute`);
    expect(look).toBeGreaterThanOrEqual(0);
    expect(approval).toBeGreaterThan(look); // the build starts in the chosen look
    expect(build).toBeGreaterThan(approval);
    expect(JSON.parse(requests[look]?.body ?? "{}")).toEqual({
      theme_key: "clinic",
      style_key: "bento",
    });
  });

  it("does not approve when the look cannot be saved", async () => {
    const requests = stubApi(
      lookRoutes({
        [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED },
        [`PATCH ${BASE}/brand`]: {
          status: 422,
          body: { title: "Request validation failed", detail: "The platform has no UI style" },
        },
      }),
    );
    renderPage("list");

    const bar = await openLookStep();
    fireEvent.click(within(bar).getByRole("button", { name: "Approve and build" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve scope" });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Approve and build Phase 1 (MVP)" }),
    );

    await waitFor(() => {
      expect(useToasts.getState().toasts).toContainEqual(
        expect.objectContaining({
          tone: "fail",
          title: "Could not save the look, so the scope was not approved",
        }),
      );
    });
    expect(requests.some((r) => r.path === `${BASE}/scope/${SCOPE_ID}/approve`)).toBe(false);
    expect(requests.some((r) => r.path === `${BASE}/execute`)).toBe(false);
  });

  it("asks for no look when the project has design references, and builds from them", async () => {
    const figma = "https://www.figma.com/proto/o6e1u3ZRyhIux9g2jrt0aK/Flix?node-id=41-1977";
    let approved = false;
    const requests = stubApi(
      lookRoutes({
        [`GET ${BASE}/brand`]: {
          status: 200,
          body: { ...BRAND, references: [{ kind: "figma", label: "Figma: Flix", url: figma }] },
        },
        [`GET ${BASE}/scope`]: () => ({ status: 200, body: approved ? APPROVED : PROPOSED }),
        [`POST ${BASE}/scope/${SCOPE_ID}/approve`]: () => {
          approved = true;
          return { status: 200, body: APPROVED };
        },
        [`POST ${BASE}/execute`]: {
          status: 202,
          body: { id: "run-1", run_no: 1, kind: "build", status: "queued" },
        },
      }),
    );
    renderPage("list");

    const note = await screen.findByRole("region", { name: "Design references" });
    expect(
      within(note).getByText("The look comes from your design references"),
    ).toBeInTheDocument();
    expect(within(note).getByRole("link", { name: "Figma: Flix" })).toHaveAttribute("href", figma);
    // One step: no look to choose, approval is on the features step.
    expect(screen.queryByRole("navigation", { name: "Approval steps" })).not.toBeInTheDocument();
    const summary = screen.getByRole("region", { name: "Selection summary" });
    expect(
      within(summary).queryByRole("button", { name: /Next: choose the look/ }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(summary).getByRole("button", { name: "Approve and build" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve scope" });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Approve and build Phase 1 (MVP)" }),
    );

    expect(await screen.findByText("Office page")).toBeInTheDocument();
    // Nothing is saved over the references: no theme or UI style is chosen for the person.
    expect(requests.some((r) => r.method === "PATCH" && r.path === `${BASE}/brand`)).toBe(false);
    expect(requests.some((r) => r.path === `${BASE}/scope/${SCOPE_ID}/approve`)).toBe(true);
    expect(requests.some((r) => r.path === `${BASE}/execute`)).toBe(true);
  });

  it("shows a viewer the look step without letting them change or approve it", async () => {
    stubApi(lookRoutes({ [`GET ${BASE}/scope`]: { status: 200, body: PROPOSED } }, "viewer"));
    renderPage("list");

    const bar = await openLookStep();
    expect(screen.getByRole("radio", { name: /Bento Grid/ })).toBeDisabled();
    expect(screen.getByRole("radio", { name: /Clinic/ })).toBeDisabled();
    expect(within(bar).getByRole("button", { name: "Approve scope" })).toBeDisabled();
  });

  it("keeps step 2 closed until a feature is selected", async () => {
    stubApi(
      lookRoutes({
        [`GET ${BASE}/scope`]: {
          status: 200,
          body: { ...PROPOSED, items: [{ ...BROWSE, selected: false }, REVIEWS] },
        },
      }),
    );
    renderPage("list");

    const summary = await screen.findByRole("region", { name: "Selection summary" });
    expect(within(summary).getByRole("button", { name: /Next: choose the look/ })).toBeDisabled();
    const steps = screen.getByRole("navigation", { name: "Approval steps" });
    expect(within(steps).getByRole("button", { name: /Look and feel/ })).toBeDisabled();
  });

  it("shows the chosen look on an approved scope", async () => {
    stubApi(
      lookRoutes({
        [`GET ${BASE}/scope`]: { status: 200, body: APPROVED },
        [`GET ${BASE}/brand`]: {
          status: 200,
          body: { ...BRAND, style_key: "bento", style_chosen: true, theme_chosen: true },
        },
      }),
    );
    renderPage("list");

    expect(await screen.findByRole("heading", { name: "Look and feel" })).toBeInTheDocument();
    expect(screen.getByText(/UI style: Bento Grid\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Choose theme and logo" })).toHaveAttribute(
      "href",
      `/projects/${PROJECT}/brand`,
    );
    expect(screen.queryByRole("navigation", { name: "Approval steps" })).not.toBeInTheDocument();
  });
});
