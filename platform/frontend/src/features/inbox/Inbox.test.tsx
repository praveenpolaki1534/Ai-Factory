import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { InboxList } from "@/features/inbox/Inbox";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const SHA = "a".repeat(64);
const OPS = [
  "GET /api/v1/projects/{project_id}/approvals",
  "POST /api/v1/projects/{project_id}/approvals/{approval_id}/approve",
  "POST /api/v1/projects/{project_id}/approvals/{approval_id}/reject",
  "GET /api/v1/projects/{project_id}/questions",
  "POST /api/v1/projects/{project_id}/questions/{question_id}/answer",
];

function approval(kind: "plan" | "budget_overrun", extra: Record<string, unknown> = {}) {
  return {
    id: `ap-${kind}`,
    run_id: "run-1",
    task_id: null,
    kind,
    status: "pending",
    title: kind === "plan" ? "Approve the plan of run 1" : "Project budget reached",
    details:
      kind === "plan"
        ? {
            plan_version: 1,
            run_kind: "build",
            tasks: [{ key: "backend.api", role: "backend_dev", title: "Orders API" }],
            notes: [],
          }
        : {
            scope: "project",
            limit_usd: "5.000000",
            spent_usd: "5.010000",
            run_spent_usd: "2.400000",
            tasks: { completed: 3, remaining: 4 },
            estimate_to_completion_usd: "5.600000",
            suggested_increase_usd: "4.000000",
          },
    payload_sha256: SHA,
    required_role: kind === "plan" ? "editor" : "maintainer",
    decided_by: null,
    decided_at: null,
    decision_note: null,
    expires_at: "2026-11-11T10:00:00.000Z",
    created_at: "2026-11-10T10:00:00.000Z",
    ...extra,
  };
}

const QUESTION = {
  id: "q-1",
  run_id: "run-1",
  task_id: "t-1",
  task_key: "backend.payments",
  question: "Which payment provider should checkout use?",
  options: [
    { id: "stripe", label: "Stripe" },
    { id: "paypal", label: "PayPal" },
  ],
  default_option: "stripe",
  impact: "Decides the payments module.",
  blocking_requirements: ["REQ-012"],
  status: "open",
  answer: null,
  answered_by: null,
  answered_at: null,
  expires_at: "2026-11-11T10:00:00.000Z",
  created_at: "2026-11-10T10:00:00.000Z",
};

function renderInbox(myRole: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <InboxList projectId={PROJECT} myRole={myRole} />
    </QueryClientProvider>,
  );
}

describe("inbox", () => {
  it("raises an exhausted budget with the amount and the hash of the details the person read", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/approvals`]: { status: 200, body: { items: [approval("budget_overrun")] } },
      [`GET ${BASE}/questions`]: { status: 200, body: { items: [] } },
      [`POST ${BASE}/approvals/ap-budget_overrun/approve`]: {
        status: 200,
        body: approval("budget_overrun", { status: "approved" }),
      },
    });
    renderInbox("maintainer");

    const card = await screen.findByRole("article", { name: "Project budget reached" });
    expect(within(card).getByText("$5.60")).toBeInTheDocument();
    const amount = within(card).getByLabelText("Add to the budget (USD)");
    expect(amount).toHaveValue("4.000000");
    fireEvent.change(amount, { target: { value: "6" } });
    fireEvent.click(within(card).getByRole("button", { name: /Raise budget and continue/ }));

    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST" && r.path.endsWith("/approve"))).toBe(true);
    });
    const sent = requests.find((r) => r.method === "POST" && r.path.endsWith("/approve"));
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({
      note: null,
      increase_usd: "6",
      payload_sha256: SHA,
    });
  });

  it("lets editors decide plans but not maintainer-only approvals", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/approvals`]: {
        status: 200,
        body: { items: [approval("plan"), approval("budget_overrun")] },
      },
      [`GET ${BASE}/questions`]: { status: 200, body: { items: [] } },
    });
    renderInbox("editor");
    const plan = await screen.findByRole("article", { name: "Approve the plan of run 1" });
    expect(within(plan).getByText("Orders API")).toBeInTheDocument();
    expect(within(plan).getByRole("button", { name: /Approve/ })).toBeEnabled();
    const budget = screen.getByRole("article", { name: "Project budget reached" });
    expect(
      within(budget).getByText("Only a project maintainer can decide this."),
    ).toBeInTheDocument();
    expect(within(budget).queryByRole("button", { name: /Raise budget/ })).not.toBeInTheDocument();
  });

  it("names a feature's layered sprints", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/approvals`]: {
        status: 200,
        body: {
          items: [
            approval("plan", {
              details: {
                plan_version: 1,
                run_kind: "feature",
                tasks: [
                  { key: "impact", role: "architect", title: "Impact", sprint: 0 },
                  { key: "api", role: "backend_dev", title: "Reviews API", sprint: 1 },
                  { key: "screen", role: "frontend_dev", title: "Reviews page", sprint: 2 },
                ],
                sprint_names: { "1": "Data and APIs", "2": "Screens" },
                notes: [],
              },
            }),
          ],
        },
      },
      [`GET ${BASE}/questions`]: { status: 200, body: { items: [] } },
    });
    renderInbox("editor");
    const plan = await screen.findByRole("article", { name: "Approve the plan of run 1" });
    const rows = within(plan)
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(rows).toEqual(
      expect.arrayContaining(["Foundation", "Sprint 1: Data and APIs", "Sprint 2: Screens"]),
    );
  });

  it("shows a release's plan by sprint, the foundation first", async () => {
    const task = (key: string, title: string, sprint: number, role = "backend_dev") => ({
      key,
      role,
      title,
      sprint,
    });
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/approvals`]: {
        status: 200,
        body: {
          items: [
            approval("plan", {
              details: {
                plan_version: 1,
                run_kind: "build",
                tasks: [
                  task("orders-ui", "Orders screens", 2, "frontend_dev"),
                  task("design", "Architecture design", 0, "architect"),
                  task("signin", "Sign-in API", 1),
                  task("orders", "Orders API", 2),
                ],
                notes: [
                  `V11 docs waits for the code: ${Array.from({ length: 40 }, (_, i) => `s1-task-${String(i)}`).join(", ")}`,
                  "V14 added starter-kit",
                ],
              },
            }),
          ],
        },
      },
      [`GET ${BASE}/questions`]: { status: 200, body: { items: [] } },
    });
    renderInbox("editor");
    const plan = await screen.findByRole("article", { name: "Approve the plan of run 1" });
    expect(
      within(plan).getByText(/4 tasks in plan v1 for a build run, in 2 sprints/),
    ).toBeInTheDocument();
    const rows = within(plan)
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(rows.slice(0, 7)).toEqual([
      "Foundation",
      expect.stringContaining("Architecture design"),
      "Sprint 1",
      expect.stringContaining("Sign-in API"),
      "Sprint 2",
      expect.stringContaining("Orders screens"),
      expect.stringContaining("Orders API"),
    ]);
    // The planner's notes are collapsed, and a note that lists every task names a few.
    expect(within(plan).getByText("2 planner notes")).toBeInTheDocument();
    expect(
      within(plan).getByText(
        "V11 docs waits for the code: s1-task-0, s1-task-1, s1-task-2, s1-task-3 and 36 more",
      ),
    ).toBeInTheDocument();
  });

  it("tells the approver of a migration plan how its golden cases were made", async () => {
    const migration = (id: string, recording: Record<string, unknown>) =>
      approval("plan", {
        id,
        details: {
          plan_version: 1,
          run_kind: "migrate",
          tasks: [{ key: "migrate-post", role: "migration", title: "Migrate Post" }],
          notes: [],
          equivalence: { origin: "static", cases: 14, recording },
        },
      });
    const statik = migration("ap-static", {
      status: "not_recorded",
      reason: "installing the source's dependencies needs the egress proxy",
    });
    const recorded = migration("ap-recorded", {
      status: "recorded",
      recorded: 6,
      disagreed: [{ case_id: "GC-1", static_status: 404, recorded_status: 401 }],
    });
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/approvals`]: {
        status: 200,
        body: { items: [statik, recorded, approval("plan")] },
      },
      [`GET ${BASE}/questions`]: { status: 200, body: { items: [] } },
    });
    renderInbox("editor");
    const [first, second, third] = await screen.findAllByRole("article", {
      name: "Approve the plan of run 1",
    });
    if (!first || !second || !third) throw new Error("expected three plan approvals");
    // Static cases only: the reason, and that approving accepts unproven runtime equivalence.
    expect(within(first).getByText(/Runtime equivalence is not proven/)).toBeInTheDocument();
    expect(within(first).getByText(/needs the egress proxy/)).toBeInTheDocument();
    // Recorded on the running source: no acceptance needed, and the disagreement is named.
    expect(within(second).getByText(/6 golden cases were recorded/)).toBeInTheDocument();
    expect(within(second).getByText(/answered 1 case differently/)).toBeInTheDocument();
    expect(within(second).queryByText(/Runtime equivalence is not proven/)).toBeNull();
    // A build plan has no such note.
    expect(within(third).queryByText(/golden case/)).toBeNull();
  });

  it("shows a modernize plan's goals and what the untouched code passed", async () => {
    const modernize = approval("plan", {
      id: "ap-modernize",
      title: "Approve the plan of run 2",
      details: {
        plan_version: 1,
        run_kind: "modernize",
        tasks: [{ key: "impact", role: "architect", title: "Impact of the modernization" }],
        notes: [],
        modernize: {
          operations: ["code_refactoring", "improve_testing"],
          scope_paths: [],
          baseline: {
            commit_sha: "f00d1e2" + "0".repeat(33),
            gates: {
              compile: "pass",
              db_migration: "not_run",
              backend_start: "pass",
              security: "fail",
              regression_tests: "warn",
            },
            tests: { total: 6, passed: 5, failed: 1, known: ["tests.test_notes::test_export"] },
          },
        },
        impact: {
          available: true,
          index_commit: "f00d1e2" + "0".repeat(33),
          index_ready: true,
          existing_total: 2,
          existing: ["README.md", "app/notes.py"],
          new_places: ["docs/MODERNIZATION.md"],
          dependents_total: 1,
          dependents: ["app/main.py"],
          tests_total: 1,
          tests: ["tests/test_notes.py"],
          database: true,
          sensitive: [],
          risk: { level: "medium", factors: ["changes the database migrations"] },
          by_task: [],
        },
      },
    });
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/approvals`]: { status: 200, body: { items: [modernize] } },
      [`GET ${BASE}/questions`]: { status: 200, body: { items: [] } },
    });
    renderInbox("editor");
    const card = await screen.findByRole("article", { name: "Approve the plan of run 2" });
    // 15 §17: what the plan reaches in the existing code, before the person approves it.
    expect(card).toHaveTextContent(
      "Impact: changes 2 existing files, adds files in 1 place; 1 other file imports them; 1 test file covers them.",
    );
    expect(card).toHaveTextContent("Risk: medium (changes the database migrations).");
    expect(within(card).getByText("app/main.py")).toBeInTheDocument();
    expect(within(card).getByText(/from the code index at commit f00d1e2/)).toBeInTheDocument();
    expect(
      within(card).getByText("Code modernization and refactoring, Improve testing.", {
        exact: false,
      }),
    ).toBeInTheDocument();
    expect(
      within(card).getByText(
        "Measured on the untouched code (commit f00d1e2): it passes compile and backend start; it fails security. 6 tests, 5 passing; 1 already failing (known failures).",
      ),
    ).toBeInTheDocument();
    expect(within(card).getByText(/every test that passed must still pass/)).toBeInTheDocument();
  });

  it("shows how an extend feature fits into the application, with its baseline", async () => {
    const feature = approval("plan", {
      id: "ap-feature",
      title: "Approve the plan of run 3",
      details: {
        plan_version: 1,
        run_kind: "feature",
        tasks: [{ key: "impact", role: "architect", title: "Impact of leave requests" }],
        notes: [],
        feature: {
          constraints: ["Do not change GET /api/employees"],
          baseline: {
            commit_sha: "beef" + "0".repeat(36),
            gates: { compile: "pass", backend_start: "pass", regression_tests: "pass" },
            tests: { total: 12, passed: 12, failed: 0, known: [] },
          },
        },
        fit: {
          modules: [{ module: "app/modules/users", paths: ["app/modules/users/models.py"] }],
          new_places: ["frontend/src/features/leaves/** (in frontend/src)"],
          endpoints: ["GET /users"],
          tables: [],
          workflows: ["LeaveStatus: pending, approved, rejected"],
          roles: ["admin", "manager"],
          reuse: [
            {
              name: "DataTable",
              path: "frontend/src/components/DataTable.tsx",
              used_by: 3,
              props: ["columns", "rows"],
              why: "named like what the feature needs",
            },
            {
              name: "Button",
              path: "frontend/src/components/Button.tsx",
              used_by: 14,
              props: ["variant"],
              why: "a building block used across the application",
            },
          ],
          navigation: [
            { name: "AppShell", path: "frontend/src/layout/AppShell.tsx", kind: "layout" },
            { name: "Routes", path: "frontend/src/App.tsx", kind: "routes" },
          ],
          risks: ["`app/modules/users` is used by 6 other modules: the change reaches them too."],
          builds_screens: true,
        },
      },
    });
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/approvals`]: { status: 200, body: { items: [feature] } },
      [`GET ${BASE}/questions`]: { status: 200, body: { items: [] } },
    });
    renderInbox("editor");
    const card = await screen.findByRole("article", { name: "Approve the plan of run 3" });
    expect(within(card).getByText("Do not change GET /api/employees")).toBeInTheDocument();
    expect(within(card).getByText(/12 tests, 12 passing/)).toBeInTheDocument();
    const fits = within(card).getByRole("region", { name: "Fits into your application" });
    expect(fits).toHaveTextContent("Changes app/modules/users.");
    expect(fits).toHaveTextContent("Adds frontend/src/features/leaves/** (in frontend/src).");
    expect(within(fits).getByText("DataTable")).toBeInTheDocument();
    expect(within(fits).getByText("DataTable").closest("li")).toHaveAttribute(
      "title",
      "frontend/src/components/DataTable.tsx: named like what the feature needs",
    );
    expect(fits).toHaveTextContent(
      "New screens join the navigation through frontend/src/layout/AppShell.tsx, frontend/src/App.tsx.",
    );
    expect(fits).toHaveTextContent(
      "Works with GET /users, LeaveStatus: pending, approved, rejected.",
    );
    expect(fits).toHaveTextContent("Roles in the application: admin, manager.");
    expect(
      within(fits).getByText(
        "app/modules/users is used by 6 other modules: the change reaches them too.",
      ),
    ).toBeInTheDocument();
  });

  it("answers a question with the chosen option", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/approvals`]: { status: 200, body: { items: [] } },
      [`GET ${BASE}/questions`]: { status: 200, body: { items: [QUESTION] } },
      [`POST ${BASE}/questions/q-1/answer`]: {
        status: 200,
        body: { ...QUESTION, status: "answered" },
      },
    });
    renderInbox("editor");
    const card = await screen.findByRole("article", { name: QUESTION.question });
    expect(within(card).getByRole("radio", { name: /Stripe/ })).toBeChecked();
    fireEvent.click(within(card).getByRole("radio", { name: /PayPal/ }));
    fireEvent.click(within(card).getByRole("button", { name: /Send answer/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST" && r.path.endsWith("/answer"))).toBe(true);
    });
    const sent = requests.find((r) => r.method === "POST" && r.path.endsWith("/answer"));
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({ option_id: "paypal", text: null });
  });

  it("names the endpoints when the backend serves neither approvals nor questions", async () => {
    stubApi(catalogRoute([]));
    renderInbox("maintainer");
    expect(await screen.findByText(/Approvals and questions arrives in P3/)).toBeInTheDocument();
  });
});
