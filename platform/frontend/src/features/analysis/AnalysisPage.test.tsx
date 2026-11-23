import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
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

const SHOT = "01a1a7f7-6666-7000-8000-000000000006";

/** The source's pages and layout (AppModel 1.3.0), as the Laravel extractor reads them. */
const PAGES = {
  screens: [
    {
      id: "UI-auth-login",
      name: "Log in",
      endpoint_id: "EP-auth-show-login",
      view: "auth.login",
      template: "resources/views/auth/login.blade.php",
      layout_id: "LAYOUT-layouts-app",
      heading: "Log in",
      fields: [
        { name: "email", type: "email", label: "Email address", required: true },
        { name: "password", type: "password", label: "Password", required: true },
      ],
      actions: [{ label: "Log in", method: "POST", target: "/login" }],
    },
  ],
  layouts: [
    {
      id: "LAYOUT-layouts-app",
      view: "layouts.app",
      template: "resources/views/layouts/app.blade.php",
      title: "Mini Blog",
      navigation: [
        { label: "Home", target: "/" },
        { label: "Posts", target: "/api/posts" },
      ],
    },
  ],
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

  it("shows the analysis reports one at a time, with what each did not check", async () => {
    const FEATURES = "01a1a7f7-4444-7000-8000-000000000004";
    const SECURITY = "01a1a7f7-5555-7000-8000-000000000005";
    const withReports = {
      ...REPORT,
      metadata: {
        stack: "laravel",
        reports: { feature_inventory: FEATURES, security_report: SECURITY },
      },
    };
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [withReports] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: {
        status: 200,
        body: { ...withReports, content: CONTENT },
      },
      [`GET ${BASE}/reports/ta_${FEATURES}`]: {
        status: 200,
        body: {
          ...REPORT,
          id: `ta_${FEATURES}`,
          type: "feature_inventory",
          content: {
            report_type: "feature_inventory",
            summary: { features: 1, use_cases: 2 },
            features: [
              {
                id: "F-post",
                name: "Post",
                endpoints: ["GET /api/posts", "POST /api/posts"],
                evidence: ["routes/api.php", "app/Policies/PostPolicy.php"],
              },
            ],
            not_checked: [
              { what: "feature names in the business's words", why: "needs a model call" },
            ],
          },
        },
      },
      [`GET ${BASE}/reports/ta_${SECURITY}`]: {
        status: 200,
        body: {
          ...REPORT,
          id: `ta_${SECURITY}`,
          type: "security_report",
          content: {
            report_type: "security_report",
            summary: { findings: 1, by_severity: { low: 1 } },
            findings: [
              {
                severity: "low",
                category: "secrets",
                finding: "a credential assigned a literal value",
                source_ref: "database/seeders/DatabaseSeeder.php:16",
              },
            ],
            not_checked: [],
          },
        },
      },
    });
    renderPage();
    fireEvent.click(await screen.findByRole("tab", { name: "Reports" }));
    // Only the reports this analysis stored are offered; the first opens.
    const nav = screen.getByRole("navigation", { name: "Analysis reports" });
    expect(
      within(nav)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Features", "Security"]);
    expect(await screen.findByText("GET /api/posts, POST /api/posts")).toBeInTheDocument();
    expect(screen.getByText("routes/api.php, app/Policies/PostPolicy.php")).toBeInTheDocument();
    expect(screen.getByText("feature names in the business's words")).toBeInTheDocument();

    fireEvent.click(within(nav).getByRole("button", { name: "Security" }));
    expect(await screen.findByText("a credential assigned a literal value")).toBeInTheDocument();
    expect(screen.getByText("database/seeders/DatabaseSeeder.php:16")).toBeInTheDocument();
    expect(screen.getByText("low: 1")).toBeInTheDocument();
    expect(screen.queryByText("Not checked")).not.toBeInTheDocument();
  });

  it("shows the framework's own route listing checked against the inventory", async () => {
    const complete = {
      status: "checked",
      tool: "artisan route:list",
      routes: 2,
      covered: 2,
      complete: true,
      missing: [],
      static_only: [],
    };
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [REPORT] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: {
        status: 200,
        body: { ...REPORT, content: { ...CONTENT, introspection: complete } },
      },
    });
    renderPage();
    expect(
      await screen.findByText(/lists\s+2 routes, and every one is in the inventory/),
    ).toBeInTheDocument();
    cleanup();

    const missing = {
      ...complete,
      routes: 3,
      covered: 2,
      complete: false,
      missing: [
        {
          method: "POST",
          path: "/api/reports/{kind}",
          action: "App\\Http\\Controllers\\ReportController@make",
          name: "reports.make",
        },
      ],
    };
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [REPORT] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: {
        status: 200,
        body: { ...REPORT, content: { ...CONTENT, introspection: missing } },
      },
    });
    renderPage();
    expect(await screen.findByText("Routes the code reading missed")).toBeInTheDocument();
    expect(screen.getByText(/1 is not in the inventory/)).toBeInTheDocument();
    expect(screen.getAllByText("/api/reports/{kind}").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("tab", { name: /Gaps/ }));
    expect(screen.getByText(/the running application registers this route/)).toBeInTheDocument();
    cleanup();

    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [REPORT] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: {
        status: 200,
        body: {
          ...REPORT,
          content: {
            ...CONTENT,
            introspection: {
              status: "not_checked",
              reason: "installing the source's dependencies needs the egress proxy",
            },
          },
        },
      },
    });
    renderPage();
    expect(await screen.findByText(/Runtime route check not run: installing/)).toBeInTheDocument();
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

  it("asks how the migrated UI should look, then starts the migration", async () => {
    let started = false;
    const job = {
      id: "01a1a7f7-4444-7000-8000-000000000004",
      run_id: "01a1a7f7-5555-7000-8000-000000000005",
      run_no: 2,
      run_status: "waiting_approval",
      source_stack: { backend: "laravel@11" },
      target_stack: {},
      strategy: "complete",
      preservation: "rewrite_ui",
      ui: { mode: "modernize", layout: "dashboard" },
      data_migration: "none",
      stage: "planning",
      mapping_summary: { complete: true },
      modules_total: 3,
      modules_done: 0,
      app_model_report_id: REPORT.id,
      equivalence_summary: {
        status: "planned",
        golden: { cases: 14, critical: 12, by_kind: { route: 8, anonymous: 4 } },
      },
      error: null,
      created_at: "2026-11-17T11:00:00.000Z",
      completed_at: null,
    };
    const requests = stubApi({
      ...catalogRoute([
        ...OPS,
        "GET /api/v1/projects/{project_id}/migrations",
        "POST /api/v1/projects/{project_id}/migrate",
        "GET /api/v1/migration/ui-layouts",
      ]),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [REPORT] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: {
        status: 200,
        body: {
          ...REPORT,
          content: {
            ...CONTENT,
            app_model: { ...CONTENT.app_model, ...PAGES },
            screenshots: {
              status: "taken",
              pages: [
                {
                  key: "UI-auth-login",
                  path: "/login",
                  status: 200,
                  title: "Log in",
                  error: null,
                  artifact_id: SHOT,
                },
              ],
            },
          },
        },
      },
      "GET /api/v1/migration/ui-layouts": {
        status: 200,
        body: {
          items: [
            { id: "sidebar", name: "Sidebar workspace", summary: "A fixed sidebar." },
            { id: "dashboard", name: "Dashboard", summary: "A home dashboard." },
          ],
        },
      },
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
    const choice = await screen.findByRole("radiogroup", {
      name: "UI of the migrated application",
    });
    // Keeping the UI shows the source's own pages and navigation, from its templates.
    const same = within(choice).getByRole("radio", { name: /Keep the same UI/ });
    expect(within(same).getByText("Log in")).toBeInTheDocument();
    expect(within(same).getByText("Email address, Password")).toBeInTheDocument();
    expect(within(same).getByText("Navigation: Home · Posts")).toBeInTheDocument();
    // With the page as the running source showed it (P6 UI slice 2).
    const shot = within(same).getByRole("img", { name: "The Log in page as the source shows it" });
    expect(shot).toHaveAttribute("src", `/api/v1/projects/${PROJECT}/screenshots/ta_${SHOT}`);
    // Each layout is previewed with this application's areas, not invented ones.
    const dashboard = await within(choice).findByRole("radio", { name: /Dashboard/ });
    expect(within(dashboard).getAllByText("Post").length).toBeGreaterThan(0);
    // The header's button waits while the choice is open; the panel's starts the run.
    const [header, startButton] = screen.getAllByRole("button", { name: /Start migration/ });
    if (!header || !startButton) throw new Error("expected the header's and the panel's button");
    expect(header).toBeDisabled();
    expect(startButton).toBeDisabled(); // nothing chosen yet
    fireEvent.click(dashboard);
    expect(dashboard).toHaveAttribute("aria-checked", "true");
    fireEvent.click(startButton);
    expect(await screen.findByText(/waits for your approval in the Inbox/)).toBeInTheDocument();
    expect(screen.getByText("Run #2")).toBeInTheDocument();
    expect(
      screen.getByText(/14 golden cases \(12 critical\) read from the source/),
    ).toBeInTheDocument();
    const post = requests.find((r) => r.method === "POST");
    expect(JSON.parse(post?.body ?? "{}")).toMatchObject({
      strategy: "complete",
      ui: { mode: "modernize", layout: "dashboard" },
      target: { backend: { framework: "fastapi" }, frontend: { framework: "react" } },
    });
    expect(post?.headers.get("Idempotency-Key")).toBeTruthy();
    // A migration in progress cannot be started twice.
    expect(screen.getByRole("button", { name: /Start migration/ })).toBeDisabled();
  });

  it("shows the modules migrated and which golden cases answer differently", async () => {
    const job = {
      id: "01a1a7f7-4444-7000-8000-000000000004",
      run_id: "01a1a7f7-5555-7000-8000-000000000005",
      run_no: 2,
      run_status: "running",
      source_stack: { backend: "laravel@11" },
      target_stack: {},
      strategy: "complete",
      preservation: "strict",
      data_migration: "none",
      stage: "fix_loop",
      mapping_summary: { complete: true },
      modules_total: 3,
      modules_done: 3,
      app_model_report_id: REPORT.id,
      equivalence_summary: {
        status: "fail",
        golden: { cases: 3, critical: 2, by_kind: { route: 2, listing: 1 } },
        cases_total: 3,
        equal: 2,
        different: 1,
        critical_total: 2,
        critical_equal: 1,
        runtime_cases: 0,
      },
      error: null,
      created_at: "2026-11-17T11:00:00.000Z",
      completed_at: null,
    };
    const golden = (
      caseId: string,
      statement: string,
      klass: string,
      verdict: { equal: boolean; status: number | null; difference: string | null },
    ) => ({
      case_id: caseId,
      endpoint_id: "EP-post-store",
      kind: "anonymous",
      class: klass,
      origin: "static",
      module: "post",
      statement,
      request: { method: "POST", path: "/api/posts" },
      expected: { status: 401 },
      source_refs: ["routes/api.php:14"],
      verdict,
    });
    stubApi({
      ...catalogRoute([
        ...OPS,
        "GET /api/v1/projects/{project_id}/migrations",
        "GET /api/v1/projects/{project_id}/migrations/{migration_job_id}/golden-cases",
      ]),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [REPORT] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: { status: 200, body: { ...REPORT, content: CONTENT } },
      [`GET ${BASE}/migrations`]: { status: 200, body: { items: [job] } },
      [`GET ${BASE}/migrations/${job.id}/golden-cases`]: {
        status: 200,
        body: {
          summary: { cases: 3 },
          replay: {
            status: "fail",
            reason: null,
            commit_sha: "abcdef0123456789abcdef0123456789abcdef01",
            checked_at: "2026-11-17T12:00:00.000Z",
          },
          items: [
            golden("GC-post-index-route", "GET /api/posts exists on the target", "critical", {
              equal: true,
              status: null,
              difference: null,
            }),
            golden(
              "GC-post-index-listing",
              "GET /api/posts answers 200 with Laravel's paginator (15 per page)",
              "standard",
              { equal: true, status: 200, difference: null },
            ),
            golden(
              "GC-post-store-anonymous",
              "POST /api/posts without signing in answers 401",
              "critical",
              { equal: false, status: 201, difference: "status 201, expected 401" },
            ),
          ],
        },
      },
    });
    renderPage();
    expect(await screen.findByText("Modules migrated: 3 of 3")).toBeInTheDocument();
    expect(screen.getByText("Fixing differences")).toBeInTheDocument();
    expect(
      screen.getByText(/1 of 3 golden cases answer differently from the source/),
    ).toBeInTheDocument();
    // What differs comes first, with what the target answered.
    const [first, second] = within(
      await screen.findByRole("list", { name: "Golden cases" }),
    ).getAllByRole("listitem");
    if (!first || !second) throw new Error("expected the golden cases to be listed");
    expect(first).toHaveTextContent("POST /api/posts without signing in answers 401");
    expect(first).toHaveTextContent("status 201, expected 401");
    expect(within(first).getByLabelText("Different")).toBeInTheDocument();
    expect(within(second).getByLabelText("Equal")).toBeInTheDocument();
    expect(screen.getByText(/Last replay .* on abcdef01/)).toBeInTheDocument();
  });

  it("says why the equivalence warns and how many cases ran on the source", async () => {
    // The live Laravel migration: 18 cases recorded on the running source, and a warning only
    // because one endpoint had none. The page used to say the source could not run at all.
    const job = {
      id: "01a1a7f7-4444-7000-8000-000000000014",
      run_id: "01a1a7f7-5555-7000-8000-000000000015",
      run_no: 2,
      run_status: "completed",
      source_stack: { backend: "laravel@11" },
      target_stack: {},
      strategy: "complete",
      preservation: "strict",
      data_migration: "none",
      stage: "done",
      mapping_summary: { complete: true },
      modules_total: 3,
      modules_done: 3,
      app_model_report_id: REPORT.id,
      equivalence_summary: {
        status: "warn",
        reason: "1 of 8 endpoints have no case recorded on the source, only static ones",
        golden: { cases: 26, critical: 17, by_kind: { route: 8, signed_in: 9 } },
        cases_total: 26,
        equal: 26,
        different: 0,
        critical_total: 17,
        critical_equal: 17,
        runtime_cases: 18,
      },
      error: null,
      created_at: "2026-11-23T00:30:00.000Z",
      completed_at: "2026-11-23T01:44:00.000Z",
    };
    stubApi({
      ...catalogRoute([...OPS, "GET /api/v1/projects/{project_id}/migrations"]),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [REPORT] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: { status: 200, body: { ...REPORT, content: CONTENT } },
      [`GET ${BASE}/migrations`]: { status: 200, body: { items: [job] } },
    });
    renderPage();
    expect(
      await screen.findByText(
        "26 of 26 golden cases answer as the source does, 18 of them recorded on the running source application. 1 of 8 endpoints have no case recorded on the source, only static ones.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/cannot run in a sandbox/)).toBeNull();
  });

  it("shows the migration report on request and offers it as Markdown", async () => {
    const job = {
      id: "01a1a7f7-6666-7000-8000-000000000006",
      run_id: "01a1a7f7-7777-7000-8000-000000000007",
      run_no: 3,
      run_status: "completed",
      source_stack: { backend: "laravel@11" },
      target_stack: {},
      strategy: "complete",
      preservation: "strict",
      data_migration: "none",
      stage: "done",
      mapping_summary: { complete: true },
      modules_total: 3,
      modules_done: 3,
      app_model_report_id: REPORT.id,
      equivalence_summary: {},
      error: null,
      created_at: "2026-11-18T09:00:00.000Z",
      completed_at: "2026-11-18T09:42:00.000Z",
    };
    const markdown = [
      "# Migration report: Laravel to FastAPI + React",
      "",
      "## 1. Summary",
      "",
      "- Modules migrated: 3 of 3",
      "",
      "## 8. Limitations",
      "",
      "| Element | Category |",
      "|---|---|",
      "| Runtime equivalence | runtime_only |",
      "",
    ].join("\n");
    const requests = stubApi({
      ...catalogRoute([
        ...OPS,
        "GET /api/v1/projects/{project_id}/migrations",
        "GET /api/v1/projects/{project_id}/migrations/{migration_job_id}/report",
      ]),
      [`GET ${BASE}/reports`]: { status: 200, body: { items: [REPORT] } },
      [`GET ${BASE}/reports/${REPORT.id}`]: { status: 200, body: { ...REPORT, content: CONTENT } },
      [`GET ${BASE}/migrations`]: { status: 200, body: { items: [job] } },
      [`GET ${BASE}/migrations/${job.id}/report`]: {
        status: 200,
        body: {
          kind: "final",
          generated_at: "2026-11-18T10:00:00.000Z",
          body: {},
          markdown,
          stored: [],
        },
      },
    });
    renderPage();
    const show = await screen.findByRole("button", { name: /Show report/ });
    // Nothing is fetched until the person asks for the report.
    expect(requests.some((r) => r.path.endsWith("/report"))).toBe(false);
    fireEvent.click(show);
    expect(
      await screen.findByRole("heading", { name: "Migration report: Laravel to FastAPI + React" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Runtime equivalence" })).toBeInTheDocument();
    expect(screen.getByText(/Final report, built/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Download Markdown/ })).toBeInTheDocument();
  });
});
