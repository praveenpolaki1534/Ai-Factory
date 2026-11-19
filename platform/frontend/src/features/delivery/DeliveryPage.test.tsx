import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

const SCORECARD_OPS = [
  ...OPS,
  "GET /api/v1/projects/{project_id}/scorecard",
  "POST /api/v1/projects/{project_id}/features",
  "POST /api/v1/projects/{project_id}/readiness",
];

const CARD = {
  status: "ready",
  reason: null,
  commit_sha: "c".repeat(40),
  version_no: 3,
  computed_at: "2026-11-18T10:00:00.000Z",
  target: 8.5,
  readiness: null,
  overall: 6.4,
  counts: { pass: 3, warn: 1, fail: 2 },
  areas: [
    {
      key: "security",
      label: "Security",
      score: 5,
      checks: [
        {
          id: "xss",
          label: "Rich text goes through a sanitizer",
          weight: 3,
          status: "fail",
          detail: "1 place renders HTML that nothing sanitized.",
          fix: "Show rich text through a sanitizer (the kit's SafeHtml).",
          evidence: [{ file: "frontend/src/Quiz.tsx", line: 12 }],
        },
        {
          id: "secrets",
          label: "No credentials in the code",
          weight: 3,
          status: "pass",
          detail: "No credential found.",
          fix: "",
          evidence: [],
        },
      ],
    },
    {
      key: "delivery",
      label: "DevOps and delivery",
      score: 6.7,
      checks: [
        {
          id: "ci",
          label: "A CI workflow",
          weight: 2,
          status: "fail",
          detail: "No CI workflow.",
          fix: "Add a CI workflow that lints, tests and builds.",
          evidence: [],
        },
        {
          id: "compression",
          label: "Static files are compressed",
          weight: 1,
          status: "warn",
          detail: "nginx serves without gzip.",
          fix: "Turn on gzip in nginx.conf.",
          evidence: [{ file: "frontend/nginx.conf", line: null }],
        },
        {
          id: "healthchecks",
          label: "Containers have health checks",
          weight: 1,
          status: "pass",
          detail: "Every service has one.",
          fix: "",
          evidence: [],
        },
      ],
    },
    {
      key: "docs",
      label: "Documentation",
      score: 10,
      checks: [
        {
          id: "readme",
          label: "A README that says how to run it",
          weight: 1,
          status: "pass",
          detail: "README with 5 sections.",
          fix: "",
          evidence: [],
        },
      ],
    },
  ],
};

function scorecardRoutes(role: string, card: object = CARD) {
  return {
    ...routes("completed", "pass", "implemented"),
    ...catalogRoute(SCORECARD_OPS),
    [`GET ${BASE}`]: { status: 200, body: { ...project("completed"), my_role: role } },
    [`GET ${BASE}/scorecard`]: { status: 200, body: card },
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

  it("scores the version by area and lists what to fix with the files behind it", async () => {
    stubApi(scorecardRoutes("viewer"));
    renderPage(run("completed"));
    const card = await screen.findByRole("region", { name: "Production readiness" });
    const overall = (await within(card).findByText("Overall score:")).parentElement;
    expect(overall).toHaveTextContent("Overall score:6.4/ 10Needs work");
    const areas = within(card).getByRole("group", { name: "Areas" });
    expect(
      within(areas).getByRole("button", { name: "Security: 5.0 of 10, 1 to fix" }),
    ).toBeInTheDocument();
    expect(
      within(areas).getByRole("button", { name: "Documentation: 10.0 of 10, every check passed" }),
    ).toBeInTheDocument();

    // Failures first, the heaviest first; passed checks stay out of the list.
    const list = within(card).getByRole("list");
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining("Rich text goes through a sanitizer"),
      expect.stringContaining("A CI workflow"),
      expect.stringContaining("Static files are compressed"),
    ]);
    expect(within(card).getByRole("heading", { name: "What to fix (3)" })).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "frontend/src/Quiz.tsx:12" })).toHaveAttribute(
      "href",
      `/projects/${PROJECT}/files?open=frontend%2Fsrc%2FQuiz.tsx&line=12`,
    );
    // A viewer reads it; only editors ask for fixes.
    expect(
      within(card).queryByRole("button", { name: /Fix with the agents/ }),
    ).not.toBeInTheDocument();
    expect(within(card).queryByRole("checkbox")).not.toBeInTheDocument();
    expect(within(card).getByText(/Editors and maintainers can ask/)).toBeInTheDocument();

    // An area shows every one of its checks, passes included.
    fireEvent.click(within(areas).getByRole("button", { name: /^Security/ }));
    expect(
      within(card).getByRole("heading", { name: "Security: every check" }),
    ).toBeInTheDocument();
    expect(within(card).getByText("No credentials in the code")).toBeInTheDocument();
    expect(within(card).queryByText("A CI workflow")).not.toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "All areas" }));
    expect(within(card).getByText("A CI workflow")).toBeInTheDocument();
  });

  it("turns the chosen checks into a change request the editor reads before sending", async () => {
    const requests = stubApi({
      ...scorecardRoutes("editor"),
      [`POST ${BASE}/features`]: { status: 202, body: { ...run("queued"), run_no: 2 } },
    });
    renderPage(run("completed"));
    const card = await screen.findByRole("region", { name: "Production readiness" });
    // Failures are chosen by default; the warning is added by hand.
    const xss = await within(card).findByRole("checkbox", {
      name: "Fix: Rich text goes through a sanitizer",
    });
    expect(xss).toBeChecked();
    expect(within(card).getByRole("checkbox", { name: "Fix: A CI workflow" })).toBeChecked();
    const gzip = within(card).getByRole("checkbox", { name: "Fix: Static files are compressed" });
    expect(gzip).not.toBeChecked();
    fireEvent.click(gzip);
    fireEvent.click(within(card).getByRole("checkbox", { name: "Fix: A CI workflow" }));
    expect(within(card).getByText(/2 checks chosen/)).toBeInTheDocument();

    fireEvent.click(within(card).getByRole("button", { name: /Fix with the agents/ }));
    const draft = within(card).getByRole("textbox", { name: "The change request" });
    const text = (draft as HTMLTextAreaElement).value;
    expect(text).toContain("readiness scorecard of version 3");
    expect(text).toContain("1. Security, Rich text goes through a sanitizer (failing)");
    expect(text).toContain("Where: frontend/src/Quiz.tsx:12");
    expect(text).toContain("2. DevOps and delivery, Static files are compressed (to improve)");
    expect(text).not.toContain("A CI workflow");

    fireEvent.change(draft, { target: { value: `${text}\nAlso keep the quiz timer.` } });
    fireEvent.click(within(card).getByRole("button", { name: "Send to the team" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST" && r.path === `${BASE}/features`)).toBe(true);
    });
    const post = requests.find((r) => r.method === "POST" && r.path === `${BASE}/features`);
    const body = JSON.parse(post?.body ?? "{}") as { description: string };
    expect(body.description).toContain("Static files are compressed");
    expect(body.description.endsWith("Also keep the quiz timer.")).toBe(true);
    // Sent: the composer closes.
    await waitFor(() => {
      expect(within(card).queryByRole("textbox")).not.toBeInTheDocument();
    });
  });

  it("lists the heaviest findings first and the rest on request", async () => {
    const checks = Array.from({ length: 10 }, (_, i) => ({
      id: `c${String(i)}`,
      label: `Check ${String(i)}`,
      weight: 10 - i,
      status: "fail",
      detail: "Failed.",
      fix: "Fix it.",
      evidence: [],
    }));
    stubApi(
      scorecardRoutes("viewer", {
        ...CARD,
        areas: [{ key: "quality", label: "Code quality", score: 0, checks }],
      }),
    );
    renderPage(run("completed"));
    const card = await screen.findByRole("region", { name: "Production readiness" });
    const list = await within(card).findByRole("list");
    expect(within(list).getAllByRole("listitem")).toHaveLength(8);
    expect(within(list).queryByText("Check 9")).not.toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Show 2 more" }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(10);
    expect(within(card).queryByRole("button", { name: /Show \d+ more/ })).not.toBeInTheDocument();
  });

  it("starts the automatic fixes of a version under the target", async () => {
    const requests = stubApi({
      ...scorecardRoutes("editor"),
      [`POST ${BASE}/readiness`]: {
        status: 202,
        body: { status: "queued", target: 8.5, max_rounds: 3, round: 0, rounds: [] },
      },
    });
    renderPage(run("completed"));
    // Under the target, the version is not production-ready yet.
    const verdict = await screen.findByRole("region", { name: "Not production-ready" });
    expect(
      await within(verdict).findByText("Production readiness is 6.4 of 10, under the 8.5 target."),
    ).toBeInTheDocument();
    const loop = await screen.findByRole("region", { name: "Automatic fixes" });
    expect(within(loop).getByText("Under the 8.5 target")).toBeInTheDocument();
    fireEvent.click(within(loop).getByRole("button", { name: "Raise to 8.5 automatically" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST" && r.path === `${BASE}/readiness`)).toBe(
        true,
      );
    });
  });

  it("follows the fix rounds, and calls the version ready once it meets the target", async () => {
    const fixing = {
      ...CARD,
      readiness: {
        status: "fixing",
        reason: null,
        target: 8.5,
        max_rounds: 3,
        round: 1,
        fix_run_no: 6,
        rounds: [{ round: 0, run_no: null, version_no: 1, score: 6.4, scored_at: null }],
        updated_at: null,
      },
    };
    stubApi(scorecardRoutes("editor", fixing));
    renderPage(run("completed"));
    const loop = await screen.findByRole("region", { name: "Automatic fixes" });
    expect(within(loop).getByText("Raising to 8.5: round 1 of 3")).toBeInTheDocument();
    expect(within(loop).getByText(/Run #6 fixes the heaviest findings/)).toBeInTheDocument();
    expect(within(loop).queryByRole("button")).not.toBeInTheDocument(); // it is on its way
    const verdict = screen.getByRole("region", { name: "Not production-ready" });
    expect(
      within(verdict).getByText("Production readiness is being raised to 8.5: round 1 of 3."),
    ).toBeInTheDocument();
    cleanup();

    const met = {
      ...CARD,
      overall: 8.7,
      readiness: {
        ...fixing.readiness,
        status: "met",
        reason: "8.7 meets the target of 8.5",
        fix_run_no: null,
        rounds: [
          ...fixing.readiness.rounds,
          { round: 1, run_no: 6, version_no: 2, score: 8.7, scored_at: null },
        ],
      },
    };
    stubApi(scorecardRoutes("editor", met));
    renderPage(run("completed"));
    const done = await screen.findByRole("region", { name: "Automatic fixes" });
    expect(within(done).getByText("Meets the 8.5 target")).toBeInTheDocument();
    const rounds = within(done).getByRole("list", { name: "Scores by round" });
    expect(rounds).toHaveTextContent("6.4delivered, version 1");
    expect(rounds).toHaveTextContent("8.7round 1, version 2, run #6");
    expect(await screen.findByRole("region", { name: "Production-ready" })).toBeInTheDocument();
  });

  it("says when the fix round waits for an approval, such as a budget increase", async () => {
    stubApi(
      scorecardRoutes("editor", {
        ...CARD,
        readiness: {
          status: "fixing",
          reason: null,
          target: 8.5,
          max_rounds: 3,
          round: 1,
          fix_run_no: 1,
          rounds: [{ round: 0, run_no: null, version_no: 1, score: 6.4, scored_at: null }],
          updated_at: null,
        },
      }),
    );
    renderPage(run("waiting_approval"));
    const loop = await screen.findByRole("region", { name: "Automatic fixes" });
    expect(within(loop).getByText("Paused: run #1 waits for an approval")).toBeInTheDocument();
    expect(within(loop).getByText(/usually for a budget increase/)).toBeInTheDocument();
    expect(within(loop).queryByText(/Nothing waits for an approval/)).not.toBeInTheDocument();
  });

  it.each([
    [{ status: "pending", commit_sha: "c".repeat(40), version_no: 3 }, "Scoring version 3"],
    [
      { status: "unavailable", reason: "The project has no validated checkpoint yet" },
      /The project has no validated checkpoint yet/,
    ],
  ])("says when the scorecard is not ready (%#)", async (body, text) => {
    stubApi(scorecardRoutes("editor", body));
    renderPage(run("completed"));
    const card = await screen.findByRole("region", { name: "Production readiness" });
    expect(await within(card).findByText(text)).toBeInTheDocument();
    expect(
      within(card).queryByRole("button", { name: /Fix with the agents/ }),
    ).not.toBeInTheDocument();
  });

  it.each([
    [false, "Blocked: possible credentials to review"],
    [true, "Blocked: credentials in the code"],
  ])(
    "says why the last ZIP was held back, and where to review it (hard: %s)",
    async (hard, text) => {
      stubApi({
        ...routes("completed", "pass", "implemented"),
        ...catalogRoute([
          ...OPS,
          "GET /api/v1/projects/{project_id}/exports",
          "POST /api/v1/projects/{project_id}/exports",
        ]),
        [`GET ${BASE}/exports`]: {
          status: 200,
          body: {
            items: [
              {
                id: "e1",
                kind: "source_zip",
                status: "failed",
                version_id: "v1",
                version_no: 3,
                commit_sha: "c".repeat(40),
                options: {},
                size_bytes: null,
                sha256: null,
                secret_scan: { blocked: true, hard_block: hard, findings_count: 1, findings: [] },
                excluded_paths: [],
                error: { code: "export_blocked_secrets", message: "The secret scan found …" },
                download_expires_at: null,
                requested_by: null,
                created_at: "2026-11-18T10:27:37.000Z",
                completed_at: "2026-11-18T10:27:41.000Z",
              },
            ],
          },
        },
      });
      renderPage(run("completed"));
      const downloads = await screen.findByRole("region", { name: "Downloads" });
      expect(await within(downloads).findByText(text)).toBeInTheDocument();
      expect(within(downloads).getByRole("link", { name: "Review" })).toHaveAttribute(
        "href",
        `/projects/${PROJECT}/versions`,
      );
      // Creating the same ZIP again would be blocked the same way.
      expect(
        within(downloads).queryByRole("button", { name: /Create ZIP/ }),
      ).not.toBeInTheDocument();
    },
  );
});
