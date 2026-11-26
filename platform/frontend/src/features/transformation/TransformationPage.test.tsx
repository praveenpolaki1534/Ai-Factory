import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { TransformationPage } from "@/features/transformation/TransformationPage";
import {
  type DossierItem,
  reviewProgress,
  TRANSFORMATION_OPS,
} from "@/features/transformation/queries";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-0000000000t1";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = Object.values(TRANSFORMATION_OPS);

function item(key: string, values: Partial<DossierItem> = {}): DossierItem {
  return {
    key,
    revision: 1,
    section: "reverse_engineering",
    kind: "business_rule",
    item_class: "existing",
    title: key,
    body_md: "",
    data: {},
    evidence: [{ kind: "code", ref: "app/Post.php:10-12" }],
    basis: "code",
    confidence: 0.9,
    origin: "model",
    status: "proposed",
    stale: false,
    depends_on: [],
    note: null,
    decided_at: null,
    updated_at: "2026-11-26T10:00:00Z",
    ...values,
  };
}

function section(key: string, title: string, values: Record<string, unknown> = {}) {
  return {
    key,
    title,
    summary: `About ${title.toLowerCase()}.`,
    role: "migration",
    status: "ready",
    stale: false,
    items: 0,
    cost_usd: "0.120000",
    model: "claude-opus-5-5",
    generated_at: "2026-11-26T10:00:00Z",
    notes: [],
    carried_from: null,
    ...values,
  };
}

function dossier(values: Record<string, unknown> = {}) {
  return {
    id: "01a1a7f7-2222-7000-8000-0000000000d1",
    version: 1,
    parent_version: null,
    status: "in_review",
    depth: "standard",
    commit_sha: "c0ffee1234567890c0ffee1234567890c0ffee12",
    run_id: "01a1a7f7-3333-7000-8000-0000000000r1",
    context: {},
    selected_strategy: null,
    sections: [
      section("reverse_engineering", "Reverse engineering", {
        items: 2,
        notes: ["rule 'Posts are limited' dropped: no line of code supports it"],
      }),
      section("business_analysis", "Business analysis", { items: 2 }),
    ],
    counts: { total: 4 },
    editable: true,
    created_at: "2026-11-26T09:00:00Z",
    approved_at: null,
    ...values,
  };
}

const RULE = "A new post is queued for the digest";
const NO_REVENUE = "No revenue model is visible in the code";
const REQUIREMENT = "Only the author edits a post";

const ITEMS: DossierItem[] = [
  item("RE-BR-001", {
    title: RULE,
    body_md: "Creating a post dispatches the digest job.",
  }),
  item("RE-REV-signals", {
    kind: "revenue",
    title: NO_REVENUE,
    basis: "assumption",
    evidence: [{ kind: "assumption", ref: "nothing found in the code" }],
    confidence: null,
  }),
  item("BA-REQ-001", {
    section: "business_analysis",
    kind: "requirement",
    title: REQUIREMENT,
    status: "approved",
  }),
  item("BA-Q-001", {
    section: "business_analysis",
    kind: "question",
    title: "Who moderates comments?",
    body_md: "The code has no moderation step.",
    basis: "assumption",
    evidence: [{ kind: "assumption", ref: "the code cannot answer this" }],
    data: { options: ["The author", "An editor"], answer: null },
  }),
];

/** The card (a `section`) of the item with this title. */
async function cardOf(title: string): Promise<HTMLElement> {
  const card = (await screen.findByRole("heading", { name: title })).closest("section");
  if (card === null) throw new Error(`no card for ${title}`);
  return card;
}

function renderPage(search = "") {
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/transformation", element: <TransformationPage /> }],
    { initialEntries: [`/projects/${PROJECT}/transformation${search}`] },
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

describe("transformation dossier", () => {
  it("starts a study with the depth and what the client states", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [] } },
      "GET /api/v1/transformation/sections": {
        status: 200,
        body: { items: [], research: { enabled: false, provider: null, cache_days: 14 } },
      },
      [`POST ${BASE}/transform`]: { status: 202, body: { id: "run-1", kind: "transform" } },
    });
    renderPage();

    expect(await screen.findByText("No study yet")).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Start a study" });
    expect(within(form).getByRole("radio", { name: /Standard/ })).toBeChecked();
    // A study that includes research says before it starts that none will be done.
    expect(await within(form).findByRole("note")).toHaveTextContent(
      "Web research is off on this platform.",
    );
    fireEvent.click(within(form).getByRole("radio", { name: /Quick/ }));
    expect(within(form).queryByRole("note")).not.toBeInTheDocument(); // quick has no research
    fireEvent.change(within(form).getByLabelText("Business objectives"), {
      target: { value: "Cut hosting cost" },
    });
    fireEvent.click(within(form).getByRole("checkbox", { name: "GDPR" }));
    fireEvent.change(within(form).getByLabelText("What a person-day costs you (USD)"), {
      target: { value: "800" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Start the study" }));

    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST")).toBe(true);
    });
    const sent = requests.find((r) => r.method === "POST");
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({
      depth: "quick",
      context: { compliance: ["GDPR"], objectives: "Cut hosting cost", day_rate_usd: 800 },
    });
    expect(sent?.headers.get("Idempotency-Key")).toBeTruthy();
  });

  it("shows each item with what it rests on, and a person decides on it", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [dossier()] } },
      [`GET ${BASE}/dossiers/1`]: { status: 200, body: { ...dossier(), items: ITEMS } },
      [`PATCH ${BASE}/dossiers/1/items/RE-BR-001`]: {
        status: 200,
        body: { item: { ...ITEMS[0], status: "approved" }, stale_sections: [] },
      },
    });
    renderPage();

    const card = within(await cardOf(RULE));
    expect(card.getByText("Verified in the code")).toBeInTheDocument();
    expect(card.getByText("Confidence 90%")).toBeInTheDocument();
    expect(card.getByText("Proposed")).toBeInTheDocument();
    expect(card.getByText("app/Post.php:10-12")).toBeInTheDocument();
    // The whole dossier's progress: questions are answered, not decided.
    expect(screen.getByText("1 of 3")).toBeInTheDocument();
    // What the platform removed is one click away, never hidden.
    expect(screen.getByText(/1 thing the platform removed or could not do/)).toBeInTheDocument();
    // An item that rests on nothing says so.
    expect(within(await cardOf(NO_REVENUE)).getByText("Assumption")).toBeInTheDocument();

    fireEvent.click(card.getByRole("button", { name: "Approve" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PATCH")).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.method === "PATCH")?.body ?? "{}")).toEqual({
      status: "approved",
    });

    // The filter narrows the section's items.
    fireEvent.click(screen.getByRole("button", { name: /Assumptions/ }));
    expect(screen.queryByRole("heading", { name: RULE })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: NO_REVENUE })).toBeInTheDocument();
  });

  it("takes a question's answer and an edit as the person's own wording", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [dossier()] } },
      [`GET ${BASE}/dossiers/1`]: { status: 200, body: { ...dossier(), items: ITEMS } },
      [`PATCH ${BASE}/dossiers/1/items/BA-Q-001`]: {
        status: 200,
        body: { item: ITEMS[3], stale_sections: [] },
      },
      [`PATCH ${BASE}/dossiers/1/items/BA-REQ-001`]: {
        status: 200,
        body: { item: ITEMS[2], stale_sections: [] },
      },
    });
    renderPage("?section=business_analysis");

    const answer = await screen.findByRole("form", { name: "Answer BA-Q-001" });
    fireEvent.click(within(answer).getByRole("button", { name: "An editor" }));
    fireEvent.click(within(answer).getByRole("button", { name: "Save the answer" }));
    await waitFor(() => {
      expect(requests.some((r) => r.path.endsWith("/BA-Q-001"))).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.path.endsWith("/BA-Q-001"))?.body ?? "{}")).toEqual({
      answer: "An editor",
    });
    // A question has no approve or reject.
    expect(within(answer).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();

    const requirement = await cardOf(REQUIREMENT);
    expect(within(requirement).getByRole("button", { name: "Approve" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(within(requirement).getByRole("button", { name: "Edit" }));
    const edit = screen.getByRole("form", { name: "Edit BA-REQ-001" });
    fireEvent.change(within(edit).getByLabelText("Title"), {
      target: { value: "Only the author or an editor edits a post" },
    });
    fireEvent.change(within(edit).getByLabelText("What it is"), {
      target: { value: "mandatory" },
    });
    fireEvent.click(within(edit).getByRole("button", { name: "Save as a new revision" }));
    await waitFor(() => {
      expect(requests.some((r) => r.path.endsWith("/BA-REQ-001"))).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.path.endsWith("/BA-REQ-001"))?.body ?? "{}")).toEqual({
      title: "Only the author or an editor edits a post",
      body_md: "",
      item_class: "mandatory",
    });
  });

  it("offers to write stale sections again as the next version", async () => {
    const stale = dossier({
      sections: [
        section("reverse_engineering", "Reverse engineering", { items: 1 }),
        section("business_analysis", "Business analysis", { items: 1, stale: true }),
      ],
    });
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [stale] } },
      [`GET ${BASE}/dossiers/1`]: {
        status: 200,
        body: { ...stale, items: [ITEMS[0], { ...ITEMS[2], stale: true }] },
      },
      [`POST ${BASE}/dossiers/1/regenerate`]: { status: 202, body: { id: "run-2" } },
    });
    renderPage();

    const note = await screen.findByRole("note");
    expect(note).toHaveTextContent("Business analysis was written before your latest changes");
    fireEvent.click(within(note).getByRole("button", { name: /Write them again as version 2/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.path.endsWith("/regenerate"))).toBe(true);
    });
    expect(requests.find((r) => r.path.endsWith("/regenerate"))?.body).toBe("{}");
  });

  it("names the chosen strategy and lets a person choose one", async () => {
    const strategy = item("ST-direct", {
      section: "strategy",
      kind: "strategy",
      item_class: "mandatory",
      title: "Strategy: Direct migration",
      basis: "assumption",
      data: { strategy: "direct", executable: "yes" },
    });
    const chosen = dossier({
      selected_strategy: "business_transformation",
      sections: [section("strategy", "Implementation strategies", { items: 1 })],
    });
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [chosen] } },
      [`GET ${BASE}/dossiers/1`]: { status: 200, body: { ...chosen, items: [strategy] } },
      [`PATCH ${BASE}/dossiers/1/items/ST-direct`]: {
        status: 200,
        body: { item: { ...strategy, status: "approved" }, stale_sections: [] },
      },
    });
    renderPage();

    const card = within(await cardOf("Strategy: Direct migration"));
    expect(screen.getByText("Business transformation")).toBeInTheDocument();
    expect(card.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    fireEvent.click(card.getByRole("button", { name: "Choose this strategy" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PATCH")).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.method === "PATCH")?.body ?? "{}")).toEqual({
      status: "approved",
    });
  });

  it("shows the requirements document assembled from the decisions", async () => {
    const withPrd = dossier({
      sections: [
        section("reverse_engineering", "Reverse engineering", { items: 1 }),
        section("requirements", "Product requirements", { items: 3 }),
      ],
    });
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [withPrd] } },
      [`GET ${BASE}/dossiers/1`]: { status: 200, body: { ...withPrd, items: [ITEMS[0]] } },
      [`GET ${BASE}/dossiers/1/prd`]: {
        status: 200,
        text: "# Product requirements: Blog\n\n## 11. Requirements\n\n#### RQ-001 · Publish in one step\n",
        contentType: "text/markdown; charset=utf-8",
      },
      [`GET ${BASE}/dossiers/1/prd/summary`]: {
        status: 200,
        body: {
          requirements: 12,
          by_class: { existing: 7, mandatory: 2, improvement: 2, future: 1 },
          by_priority: { must: 9, should: 2, could: 1 },
          undecided: 4,
          verified: 8,
          strategy: "direct",
          strategy_basis: "recommended, not yet chosen",
          phases: [
            {
              phase: 1,
              name: "Migration: preserve what exists",
              requirements: ["RQ-EX-Post"],
              must: 1,
            },
          ],
        },
      },
    });
    renderPage();

    await cardOf(RULE);
    fireEvent.click(screen.getByRole("button", { name: "Requirements document" }));
    const view = within(await screen.findByRole("region", { name: "Requirements document" }));
    expect(
      await view.findByRole("heading", { name: "Product requirements: Blog" }),
    ).toBeInTheDocument();
    expect(view.getByText("To preserve").nextElementSibling).toHaveTextContent("7");
    expect(view.getByText("Needed for the migration").nextElementSibling).toHaveTextContent("2");
    expect(
      view.getByText(/12 requirements, 4 still to decide, 8 resting on the code/),
    ).toHaveTextContent("Strategy: Direct migration (recommended, not yet chosen).");
    expect(view.getByText(/Phase 1: Migration: preserve what exists/)).toBeInTheDocument();
    expect(view.getByRole("link", { name: /Download as Markdown/ })).toHaveAttribute(
      "href",
      expect.stringContaining("/dossiers/1/prd"),
    );
    // Back to the items.
    fireEvent.click(screen.getByRole("button", { name: "Review the items" }));
    expect(await screen.findByRole("heading", { name: RULE })).toBeInTheDocument();
  });

  it("shows the prototype as it is and as proposed, in a chosen style", async () => {
    const withPrototype = dossier({
      sections: [
        section("reverse_engineering", "Reverse engineering", { items: 1 }),
        section("prototype", "Prototype", { items: 2 }),
      ],
    });
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [withPrototype] } },
      [`GET ${BASE}/dossiers/1`]: { status: 200, body: { ...withPrototype, items: [ITEMS[0]] } },
      [`GET ${BASE}/dossiers/1/prototype`]: {
        status: 200,
        body: {
          available: true,
          summary: {
            screens_today: 5,
            screens_proposed: 6,
            new: 1,
            changed: 1,
            removed: 0,
            approximate: false,
          },
          current: [],
          proposed: [],
          changes: [
            {
              key: "UI-001",
              title: "A queue of comments awaiting approval",
              status: "proposed",
              item_class: "improvement",
              screen: "new-comments",
              source: "RQ-003",
              shown: true,
            },
            {
              key: "UI-002",
              title: "Authors stay signed in",
              status: "rejected",
              item_class: "improvement",
              screen: "post-form",
              source: "PR-001",
              shown: false,
            },
          ],
          styles: [
            {
              key: "minimalism",
              name: "Minimalism",
              summary: "Flat and quiet.",
              approximate: false,
            },
            { key: "liquid-glass", name: "Liquid glass", summary: "Frosted.", approximate: true },
          ],
          layouts: ["sidebar", "topnav"],
          style: "minimalism",
          theme: "indigo",
        },
      },
    });
    const router = renderPage();

    await cardOf(RULE);
    fireEvent.click(screen.getByRole("button", { name: "Prototype" }));
    const view = within(await screen.findByRole("region", { name: "Prototype" }));
    expect(view.getByText("Screens proposed").nextElementSibling).toHaveTextContent("6");
    // The proposal alone at first, drawn by the backend in a frame that runs nothing.
    const proposed = view.getByTitle("The application as proposed");
    expect(proposed).toHaveAttribute("sandbox", "");
    expect(proposed.getAttribute("src")).toContain(
      "/dossiers/1/prototype/page?variant=proposed&style=minimalism&layout=sidebar",
    );
    expect(view.queryByTitle("The application as it is")).not.toBeInTheDocument();
    // Side by side, in another style and layout.
    fireEvent.click(view.getByRole("radio", { name: "Side by side" }));
    expect(view.getByTitle("The application as it is").getAttribute("src")).toContain(
      "variant=current",
    );
    fireEvent.change(view.getByLabelText("UI style of the proposal"), {
      target: { value: "liquid-glass" },
    });
    fireEvent.change(view.getByLabelText("Layout"), { target: { value: "topnav" } });
    expect(view.getByTitle("The application as proposed").getAttribute("src")).toContain(
      "style=liquid-glass&layout=topnav",
    );
    expect(view.getByText(/A browser can only approximate this style/)).toBeInTheDocument();
    // Each change says whether it stands, and opens among the items to be decided on.
    expect(view.getByText("not in the proposal")).toBeInTheDocument();
    fireEvent.click(view.getByRole("button", { name: /UI-001 A queue of comments/ }));
    await waitFor(() => {
      expect(router.state.location.search).toContain("section=prototype");
    });
    // Back among the items, on the prototype's section: the frames are gone.
    expect(screen.queryByTitle("The application as proposed")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Review the items" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("is submitted only when nothing stands in the way, and can be withdrawn", async () => {
    const reviewed = dossier();
    const state = {
      version: 1,
      status: "in_review",
      approval_id: null,
      approval_status: null,
      payload_sha256: null,
      can_submit: false,
      blockers: ["No strategy is chosen: approve one of the strategies."],
      strategy: null,
      strategy_name: null,
      steps: [],
      known_differences: [],
    };
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [reviewed] } },
      [`GET ${BASE}/dossiers/1`]: { status: 200, body: { ...reviewed, items: ITEMS } },
      [`GET ${BASE}/dossiers/1/approval`]: { status: 200, body: state },
    });
    renderPage();

    const panel = within(await screen.findByRole("region", { name: "Approval" }));
    expect(panel.getByText("No strategy is chosen: approve one of the strategies.")).toBeVisible();
    expect(panel.getByRole("button", { name: "Submit version 1 for approval" })).toBeDisabled();
    expect(requests.some((r) => r.method === "POST")).toBe(false);
  });

  it("shows what an approval covers, submits it and lets it be taken back", async () => {
    const reviewed = dossier();
    const ready = {
      version: 1,
      status: "in_review",
      approval_id: null,
      approval_status: null,
      payload_sha256: null,
      can_submit: true,
      blockers: [],
      strategy: "direct",
      strategy_name: "Direct migration",
      steps: [{ step: 1, name: "Improvements, round 1", requirements: ["RQ-003"], must: 0 }],
      known_differences: [
        { item: "RQ-003", title: "Comments wait for approval", endpoints: ["EP-comment-store"] },
      ],
    };
    const waiting = {
      ...ready,
      approval_id: "ap-1",
      approval_status: "pending",
      can_submit: false,
    };
    const routes: Parameters<typeof stubApi>[0] = {
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [reviewed] } },
      [`GET ${BASE}/dossiers/1`]: { status: 200, body: { ...reviewed, items: ITEMS } },
      [`GET ${BASE}/dossiers/1/approval`]: { status: 200, body: ready },
      [`POST ${BASE}/dossiers/1/submit`]: { status: 200, body: waiting },
      [`POST ${BASE}/dossiers/1/withdraw`]: { status: 200, body: ready },
    };
    const requests = stubApi(routes);
    renderPage();

    const panel = within(await screen.findByRole("region", { name: "Approval" }));
    expect(panel.getByText("Direct migration")).toBeInTheDocument();
    expect(panel.getByText("Improvements, round 1: RQ-003")).toBeInTheDocument();
    expect(
      panel.getByText("RQ-003 Comments wait for approval: EP-comment-store"),
    ).toBeInTheDocument();
    // Once submitted, the backend says it waits.
    routes[`GET ${BASE}/dossiers/1/approval`] = { status: 200, body: waiting };
    fireEvent.click(panel.getByRole("button", { name: "Submit version 1 for approval" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST" && r.path.endsWith("/submit"))).toBe(true);
    });
    expect(await panel.findByText("Waiting for approval")).toBeInTheDocument();
    fireEvent.click(panel.getByRole("button", { name: "Withdraw to change it" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST" && r.path.endsWith("/withdraw"))).toBe(true);
    });
  });

  it("starts the migration from the approved version, then its steps in order", async () => {
    const approved = dossier({ status: "approved", editable: false });
    const plan = {
      version: 1,
      approved: true,
      strategy: "direct",
      migration: { strategy: "complete", preservation: "strict", ui_mode: "same" },
      migration_run: null,
      can_migrate: true,
      reason: null,
      steps: [
        {
          step: 1,
          name: "Improvements, round 1",
          requirements: ["RQ-003"],
          must: 0,
          run: null,
          can_start: false,
          reason: "The migration comes first.",
        },
      ],
    };
    const migrated = {
      ...plan,
      migration_run: { run_id: "run-9", run_no: 9, status: "completed" },
      can_migrate: false,
      reason: "Run #9 migrated the application.",
      steps: [{ ...plan.steps[0], can_start: true, reason: null }],
    };
    const routes: Parameters<typeof stubApi>[0] = {
      ...catalogRoute([...OPS, "POST /api/v1/projects/{project_id}/migrate"]),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [approved] } },
      [`GET ${BASE}/dossiers/1`]: { status: 200, body: { ...approved, items: ITEMS } },
      [`GET ${BASE}/dossiers/1/approval`]: {
        status: 200,
        body: {
          version: 1,
          status: "approved",
          approval_id: "ap-1",
          approval_status: "approved",
          payload_sha256: null,
          can_submit: false,
          blockers: ["This version is approved."],
          strategy: "direct",
          strategy_name: "Direct migration",
          steps: [],
          known_differences: [],
        },
      },
      [`GET ${BASE}/dossiers/1/execution`]: { status: 200, body: plan },
      [`POST ${BASE}/migrate`]: { status: 202, body: { id: "run-9", migration_job_id: "job-9" } },
      [`POST ${BASE}/dossiers/1/steps/1/start`]: { status: 202, body: { id: "run-10" } },
    };
    const requests = stubApi(routes);
    renderPage();

    const panel = within(await screen.findByRole("region", { name: "Approval" }));
    expect(await panel.findByText("The migration comes first.")).toBeInTheDocument();
    routes[`GET ${BASE}/dossiers/1/execution`] = { status: 200, body: migrated };
    fireEvent.click(panel.getByRole("button", { name: "Start the migration" }));
    await waitFor(() => {
      const sent = requests.find((r) => r.method === "POST" && r.path.endsWith("/migrate"));
      expect(JSON.parse(sent?.body ?? "{}")).toMatchObject({
        dossier_version: 1,
        ui: { mode: "same" },
      });
    });
    fireEvent.click(await panel.findByRole("button", { name: "Build step 1" }));
    await waitFor(() => {
      expect(requests.some((r) => r.path.endsWith("/dossiers/1/steps/1/start"))).toBe(true);
    });
  });

  it("is read-only once approved and shows a study while it is written", async () => {
    const approved = dossier({ version: 1, status: "approved", editable: false });
    const writing = dossier({
      version: 2,
      parent_version: 1,
      status: "draft",
      sections: [
        section("reverse_engineering", "Reverse engineering", { items: 1 }),
        section("business_analysis", "Business analysis", { status: "writing", items: 0 }),
      ],
    });
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/dossiers`]: { status: 200, body: { items: [writing, approved] } },
      [`GET ${BASE}/dossiers/2`]: { status: 200, body: { ...writing, items: [ITEMS[0]] } },
      [`GET ${BASE}/dossiers/1`]: { status: 200, body: { ...approved, items: ITEMS } },
    });
    const router = renderPage("?section=business_analysis");

    expect(await screen.findByText("This section is being written.")).toBeInTheDocument();
    expect(screen.getByText(/1 of 2 sections are ready/)).toBeInTheDocument();
    // No second study can be started while one is written.
    expect(screen.getByRole("button", { name: "Start a new study" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Version"), { target: { value: "1" } });
    await waitFor(() => {
      expect(router.state.location.search).toContain("v=1");
    });
    const requirement = await cardOf(REQUIREMENT);
    expect(within(requirement).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(within(requirement).getByText("Approved")).toBeInTheDocument();
  });
});

describe("review progress", () => {
  it("counts decisions on what a person decides, not on questions", () => {
    expect(reviewProgress(ITEMS)).toEqual({
      total: 3,
      decided: 1,
      approved: 1,
      rejected: 0,
      deferred: 0,
      stale: 0,
    });
  });
});
