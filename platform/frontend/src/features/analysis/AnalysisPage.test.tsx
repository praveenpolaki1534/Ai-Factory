import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import { AnalysisPage } from "@/features/analysis/AnalysisPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "GET /api/v1/projects/{project_id}/reports",
  "GET /api/v1/projects/{project_id}/reports/{report_id}",
  "POST /api/v1/projects/{project_id}/analyze",
];
const RUN = "01a1a7f7-2222-7000-8000-000000000002";
const REPORT = {
  id: "ta_01a1a7f7-3333-7000-8000-000000000003",
  type: "source_analysis",
  name: "source-analysis.json",
  run_id: RUN,
  media_type: "application/json",
  size_bytes: 1234,
  metadata: { stack: "laravel" },
  created_at: "2026-11-17T10:00:00.000Z",
};
const provenance = (ref: string) => ({ source_refs: [ref], extractor: "static", confidence: 0.9 });
const STORE = {
  id: "EP-post-store",
  method: "POST",
  path: "/api/posts",
  handler: "App\\Http\\Controllers\\PostController@store",
  auth: { scheme: "AUTH-sanctum", required: true },
  authorization: [],
  request: { content_type: "application/json", schema_ref: "SCH-store-post-request" },
  side_effects: [],
  provenance: provenance("routes/api.php:14"),
};
const INDEX = {
  ...STORE,
  id: "EP-post-index",
  method: "GET",
  auth: { scheme: null, required: false },
  request: undefined,
  provenance: provenance("routes/api.php:10"),
};
const CONTENT = {
  stack: "laravel",
  compatibility: {
    pair: "laravel->fastapi",
    target: "fastapi+react",
    rows: [
      {
        element_id: "EP-post-index",
        kind: "endpoint",
        name: "GET /api/posts",
        mapping_status: "direct",
        rule_id: "LV-EP-ROUTE",
        target_construct: "APIRouter route",
        notes: "",
        test_hint: "Contract test per endpoint.",
        risk: "low",
      },
      {
        element_id: "ENT-user.password",
        kind: "field",
        name: "User.password",
        mapping_status: "adapted",
        rule_id: "LV-FLD-PASSWORD",
        target_construct: "bcrypt verification",
        notes: "",
        test_hint: "A seeded Laravel hash logs in on the target.",
        risk: "high",
      },
      {
        element_id: "GAP-1",
        kind: "gap",
        name: "routes/web.php:40",
        mapping_status: "manual",
        rule_id: "LV-GAP",
        target_construct: "Reviewed by a person",
        notes: "",
        test_hint: "",
        risk: "high",
      },
    ],
    summary: {
      direct: 1,
      adapted: 1,
      manual: 1,
      unsupported: 0,
      elements: 3,
      high_risk: 2,
      unclassified: [],
      complete: true,
    },
  },
  instruction_files: [
    {
      path: "AGENTS.md",
      verdict: "critical",
      findings: ["critical: instruction override (line 3)"],
    },
    { path: ".cursorrules", verdict: "clean", findings: [] },
  ],
  commit: "0123456789abcdef0123456789abcdef01234567",
  detected: [{ stack: "laravel", language: "php", version: "11" }],
  app_model: {
    source: { stack: "laravel@11", commit: "0123456789abcdef" },
    modules: [
      {
        id: "MOD-post",
        name: "Post",
        element_ids: ["EP-post-index", "EP-post-store"],
        use_cases: [
          {
            id: "UC-post-index",
            statement: "List posts",
            endpoint: "EP-post-index",
            actor: "anyone",
            authorization: [],
            validation: null,
          },
          {
            id: "UC-post-store",
            statement: "Create a post",
            endpoint: "EP-post-store",
            actor: "signed-in user",
            authorization: [],
            validation: "SCH-store-post-request",
          },
        ],
      },
    ],
    entities: [
      {
        id: "ENT-post",
        name: "Post",
        table: "posts",
        fields: [
          { name: "id", type: "integer", nullable: false, pk: true },
          { name: "slug", type: "string", nullable: false, unique: true, max_length: 255 },
        ],
        relations: [{ name: "author", kind: "many_to_one", target: "ENT-user", fk: "user_id" }],
        constraints: [],
        provenance: provenance("app/Models/Post.php:11-31"),
      },
    ],
    endpoints: [INDEX, STORE],
    schemas: [],
    auth_schemes: [
      { id: "AUTH-sanctum", kind: "token_and_session", password_hash: { algorithm: "bcrypt" } },
    ],
    policies: [],
    roles: [],
    jobs: [],
    framework_tables: [{ id: "TBL-session", table: "sessions" }],
    known_gaps: [],
    coverage: {
      endpoints: 2,
      entities: 1,
      schemas: 1,
      policies: 0,
      jobs: 0,
      use_cases: 2,
      gaps: 0,
      unmapped: [],
    },
  },
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/analysis", element: <AnalysisPage /> }],
    { initialEntries: [`/projects/${PROJECT}/analysis`] },
  );
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

describe("source analysis", () => {
  it("shows what the imported application does, by use case, endpoint and data", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [REPORT] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: { status: 200, body: { ...REPORT, content: CONTENT } },
    });
    renderPage();
    expect(await screen.findByText("Laravel 11")).toBeInTheDocument();
    expect(screen.getByText("commit 0123456")).toBeInTheDocument();
    expect(screen.getByText(/never as\s+instructions/)).toBeInTheDocument();
    expect(screen.getByText(/1 contains text that tries to direct an AI/)).toBeInTheDocument();
    expect(screen.getByText(/critical: instruction override/)).toBeInTheDocument();
    expect(screen.getByText("Create a post")).toBeInTheDocument();
    const create = screen.getByText("Create a post").closest("li") as HTMLElement;
    expect(within(create).getByText("signed-in user")).toBeInTheDocument();
    expect(within(create).getByText("validates SCH-store-post-request")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Endpoints" }));
    // Two endpoints share the path (GET and POST); the second row is the POST.
    const row = screen.getAllByText("/api/posts").at(1)?.closest("tr");
    if (!row) throw new Error("the POST /api/posts row is missing");
    expect(within(row).getByText("Signed in")).toBeInTheDocument();
    expect(within(row).getByText("routes/api.php:14")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Data" }));
    expect(screen.getByText("string(255) · unique")).toBeInTheDocument();
    expect(screen.getByText("author: many to one")).toBeInTheDocument();
    expect(screen.getByText(/Framework tables .*sessions/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /^Migration/ }));
    expect(screen.getByText("Laravel → FastAPI + React")).toBeInTheDocument();
    expect(screen.getByText("1 needs a decision")).toBeInTheDocument();
    const rowsInOrder = screen.getAllByRole("row").slice(1);
    // What needs a decision comes first.
    expect(
      within(rowsInOrder[0] ?? document.body).getByText("Needs a decision"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Proven by: A seeded Laravel hash logs in on the target."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Gaps" }));
    expect(screen.getByText("Nothing left unread")).toBeInTheDocument();
  });

  it("starts an analysis and shows it when its run has written the report", async () => {
    let started = false;
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/reports`]: () => ({
        status: 200,
        body: { items: started ? [REPORT] : [] },
      }),
      [`POST ${BASE}/analyze`]: () => {
        started = true;
        return { status: 202, body: { id: RUN, kind: "analyze", status: "queued" } };
      },
      [`GET ${BASE}/reports/${REPORT.id}`]: { status: 200, body: { ...REPORT, content: CONTENT } },
    });
    renderPage();
    expect(await screen.findByText("No analysis yet")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Analyse source/ }));
    expect(await screen.findByText("Laravel 11", {}, { timeout: 6000 })).toBeInTheDocument();
    const post = requests.find((r) => r.method === "POST");
    expect(JSON.parse(post?.body ?? "{}")).toEqual({ include_repository: true });
    expect(post?.headers.get("Idempotency-Key")).toBeTruthy();
  }, 10_000);

  it("starts a migration and shows that its plan waits for approval", async () => {
    let started = false;
    const job = {
      id: "01a1a7f7-4444-7000-8000-000000000004",
      run_id: "01a1a7f7-5555-7000-8000-000000000005",
      run_no: 2,
      run_status: "waiting_approval",
      source_stack: { backend: "laravel@11" },
      target_stack: {},
      strategy: "complete",
      preservation: "strict",
      data_migration: "none",
      stage: "planning",
      mapping_summary: { complete: true },
      modules_total: 3,
      modules_done: 0,
      app_model_report_id: REPORT.id,
      error: null,
      created_at: "2026-11-17T11:00:00.000Z",
      completed_at: null,
    };
    const requests = stubApi({
      ...catalogRoute([
        ...OPS,
        "GET /api/v1/projects/{project_id}/migrations",
        "POST /api/v1/projects/{project_id}/migrate",
      ]),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [REPORT] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: { status: 200, body: { ...REPORT, content: CONTENT } },
      [`GET ${BASE}/migrations`]: () => ({
        status: 200,
        body: { items: started ? [job] : [] },
      }),
      [`POST ${BASE}/migrate`]: () => {
        started = true;
        return {
          status: 202,
          body: { id: job.run_id, run_no: 2, kind: "migrate", migration_job_id: job.id },
        };
      },
    });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /Start migration/ }));
    expect(await screen.findByText(/waits for your approval in the Inbox/)).toBeInTheDocument();
    expect(screen.getByText("Run #2")).toBeInTheDocument();
    const post = requests.find((r) => r.method === "POST");
    expect(JSON.parse(post?.body ?? "{}")).toMatchObject({
      strategy: "complete",
      preservation: "strict",
      target: { backend: { framework: "fastapi" }, frontend: { framework: "react" } },
    });
    expect(post?.headers.get("Idempotency-Key")).toBeTruthy();
    // A migration in progress cannot be started twice.
    expect(screen.getByRole("button", { name: /Start migration/ })).toBeDisabled();
  });
});
