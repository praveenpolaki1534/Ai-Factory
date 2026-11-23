import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { routes } from "@/app/routes";
import { useOfficeUi } from "@/features/office/office-ui";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const RUN = "01a1a7f7-2222-7000-8000-000000000002";
const BASE = `/api/v1/projects/${PROJECT}`;

const ME = {
  user: {
    id: "u1",
    email: "ada@example.test",
    display_name: "Ada",
    is_platform_admin: false,
    email_verified_at: "2026-11-05T10:00:00.000Z",
    default_organization_id: ORG,
    settings: {},
    created_at: "2026-11-05T10:00:00.000Z",
  },
  organizations: [{ id: ORG, name: "Ada Co", slug: "ada-co", role: "owner" }],
};

const PROJECT_BODY = {
  id: PROJECT,
  organization_id: ORG,
  name: "Shopfront",
  slug: "shopfront",
  description: null,
  mode: "build",
  status: "developing",
  app_type: null,
  tech_stack: {},
  source_stack: null,
  target_stack: null,
  ai_mode: "balanced",
  autonomy: "supervised",
  visibility: "private",
  settings: {},
  current_version: null,
  active_run: null,
  my_role: "editor",
  stats: { documents: 0 },
  last_activity_at: "2026-11-05T10:00:00.000Z",
  created_at: "2026-11-05T10:00:00.000Z",
  updated_at: "2026-11-05T10:00:00.000Z",
};

const RUN_BODY = {
  id: RUN,
  project_id: PROJECT,
  run_no: 1,
  kind: "build",
  status: "running",
  phase: "developing",
  failure_reason: null,
  cancel_reason: null,
  trigger: "user",
  requested_by: null,
  plan_version: 1,
  git_branch: "aif/run/1",
  parent_run_id: null,
  cancel_requested_at: null,
  pause_requested_at: null,
  pause_mode: null,
  summary: {},
  started_at: "2026-11-05T10:00:00.000Z",
  completed_at: null,
  created_at: "2026-11-05T10:00:00.000Z",
  updated_at: "2026-11-05T10:00:00.000Z",
};

const TASK = {
  id: "t1",
  run_id: RUN,
  key: "backend.orders.api",
  role: "backend_dev",
  task_type: "implement_backend",
  title: "Orders API",
  status: "running",
  wait_reason: null,
  blocked_reason: null,
  priority: 50,
  critical_path: 0,
  owned_paths: ["backend/app/orders/**"],
  gates: ["unit_tests"],
  requirement_keys: [],
  is_mandatory: true,
  attempt_count: 1,
  max_attempts: 3,
  retry_at: null,
  inserted_cause: "plan",
  started_at: "2026-11-05T10:01:00.000Z",
  completed_at: null,
};

const USAGE = {
  from: null,
  to: null,
  group_by: "agent_role",
  groups: [],
  totals: {
    calls: 0,
    failed_calls: 0,
    input_tokens: 0,
    output_tokens: 0,
    cache_read_input_tokens: 0,
    cache_write_input_tokens: 0,
    cost_usd: "0.000000",
    failed_cost_usd: "0.000000",
    cache_hit_ratio: null,
  },
};

function common(runs: unknown[], operations: string[]) {
  return {
    ...catalogRoute(operations),
    "GET /api/v1/auth/me": { status: 200, body: ME },
    "GET /api/v1/projects": { status: 200, body: { items: [PROJECT_BODY], next_cursor: null } },
    [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
    [`GET ${BASE}/runs`]: { status: 200, body: { items: runs } },
    [`GET ${BASE}/usage`]: { status: 200, body: USAGE },
    [`GET ${BASE}/cost`]: {
      status: 200,
      body: {
        spent_usd: "0.412000",
        reserved_usd: "0.000000",
        tokens: { input: 182330, output: 21877, cache_read: 141020, cache_write: 0 },
        cache: { hit_ratio: null, estimated_savings_usd: "0.000000" },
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
  };
}

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

function viewport(width: number) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (query: string) => {
      const min = /min-width:\s*(\d+)px/.exec(query);
      return {
        matches: min ? width >= Number(min[1]) : false,
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      };
    },
  });
}

function stubRunningOffice() {
  stubApi({
    ...common(
      [RUN_BODY],
      [
        "GET /api/v1/projects/{project_id}/runs",
        "GET /api/v1/projects/{project_id}/tasks",
        "GET /api/v1/projects/{project_id}/runs/{run_id}/plan",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}",
      ],
    ),
    [`GET ${BASE}/tasks`]: { status: 200, body: { run_id: RUN, items: [TASK] } },
    [`GET ${BASE}/runs/${RUN}/plan`]: {
      status: 200,
      body: { plan_version: 1, nodes: [TASK], edges: [], checkpoints: [], notes: [] },
    },
    [`GET ${BASE}/tasks/t1`]: {
      status: 200,
      body: {
        ...TASK,
        spec: {},
        read_paths: [],
        condition: null,
        estimate: null,
        tier_hint: null,
        infra_retry_count: 0,
        base_commit: null,
        merged_commit: null,
        last_error: null,
        depends_on: [],
        attempts: [],
      },
    },
  });
}

beforeEach(() => {
  window.localStorage.clear();
  useOfficeUi.setState({ selectedRole: null, department: "all", command: null });
  viewport(1440);
});

afterEach(() => {
  Reflect.deleteProperty(window, "matchMedia");
});

describe("virtual office", () => {
  it("places each robot from the run's tasks and opens the agent inspector on click", async () => {
    stubRunningOffice();
    renderAt(`/projects/${PROJECT}/office`);

    // jsdom has no WebGL, so the office renders its 2D map from the same agent state.
    // The first lookup waits for the whole page and its data: slow when the suite runs loaded.
    const backend = await screen.findByRole(
      "button",
      { name: "Backend Developer: Thinking" },
      { timeout: 15_000 },
    );
    expect(
      screen.getByRole("button", { name: "Test Engineer: Not in this run" }),
    ).toBeInTheDocument();
    // The backend developer works its task; the orchestrator coordinates the running run.
    expect(screen.getByRole("toolbar", { name: "Office view" })).toHaveTextContent(
      "2 of 16 agents working",
    );

    fireEvent.click(backend);
    const panel = await screen.findByRole("complementary", { name: "Backend Developer details" });
    expect(within(panel).getByText("Orders API")).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("tab", { name: "Current task" }));
    expect(await within(panel).findByText("backend/app/orders/**")).toBeInTheDocument();
  });

  it("toggles the overview on the same agent, closes it on Escape and never moves the camera", async () => {
    stubRunningOffice();
    renderAt(`/projects/${PROJECT}/office`);
    const agent = () => screen.getByRole("button", { name: "Backend Developer: Thinking" });
    await screen.findByRole("button", { name: "Backend Developer: Thinking" }, { timeout: 15_000 });
    const details = { name: "Backend Developer details" };

    fireEvent.click(agent());
    await screen.findByRole("complementary", details);
    // Selecting highlights the agent; the camera gets no command, so the office stays still.
    expect(useOfficeUi.getState().command).toBeNull();
    expect(agent()).toHaveAttribute("aria-pressed", "true");

    // The same agent again closes the overview.
    fireEvent.click(agent());
    await waitFor(() => {
      expect(screen.queryByRole("complementary", details)).toBeNull();
    });
    expect(useOfficeUi.getState().command).toBeNull();

    // Escape closes it too and gives focus back to the agent it belonged to.
    fireEvent.click(agent());
    const panel = await screen.findByRole("complementary", details);
    within(panel).getByRole("button", { name: "Close agent details" }).focus();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("complementary", details)).toBeNull();
    });
    await waitFor(() => {
      expect(document.activeElement).toBe(agent());
    });

    // Moving the camera to an agent is an explicit request from its overview.
    fireEvent.click(agent());
    const again = await screen.findByRole("complementary", details);
    fireEvent.click(within(again).getByRole("button", { name: "Locate in the office" }));
    expect(useOfficeUi.getState().command?.value).toEqual({ kind: "locate", role: "backend_dev" });
    // On wide screens the overview takes the timeline's fixed-width column: the stage keeps its size.
    expect(screen.queryByRole("region", { name: "Activity timeline" })).toBeNull();
  });

  it("opens the overview as a drawer over the office on tablets, keeping the timeline", async () => {
    viewport(900);
    stubRunningOffice();
    renderAt(`/projects/${PROJECT}/office`);
    fireEvent.click(
      await screen.findByRole(
        "button",
        { name: "Backend Developer: Thinking" },
        { timeout: 15_000 },
      ),
    );
    const panel = await screen.findByRole("complementary", { name: "Backend Developer details" });
    const stage = screen.getByRole("toolbar", { name: "Office view" }).parentElement;
    expect(stage?.contains(panel)).toBe(true);
    expect(screen.getByRole("region", { name: "Activity timeline" })).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: "Locate in the office" }));
    expect(useOfficeUi.getState().command?.value).toEqual({
      kind: "locate",
      role: "backend_dev",
      cover: "right",
    });
  });

  it("starts the factory with an idempotency key when there is no run yet", async () => {
    const requests = stubApi({
      ...common(
        [],
        ["GET /api/v1/projects/{project_id}/runs", "POST /api/v1/projects/{project_id}/execute"],
      ),
      [`POST ${BASE}/execute`]: { status: 202, body: { ...RUN_BODY, status: "queued" } },
      // A build with no plan and no instructions starts from the project's documents.
      [`GET ${BASE}/documents`]: {
        status: 200,
        body: { items: [{ id: "d1" }], next_cursor: null },
      },
    });
    renderAt(`/projects/${PROJECT}/office`);

    expect(
      await screen.findByText("The agents are waiting for their first run"),
    ).toBeInTheDocument();
    const notice = screen.getByText("The agents are waiting for their first run").closest("div");
    fireEvent.click(within(notice as HTMLElement).getByRole("button", { name: "Start Factory" }));
    const dialog = await screen.findByRole("dialog", { name: "Start Factory" });
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/documents`)).toBe(true);
    });
    await screen.findByRole("dialog", { name: "Start Factory" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Start Factory" }));

    await screen.findByText("Factory started");
    const start = requests.find((r) => r.method === "POST" && r.path === `${BASE}/execute`);
    expect(start?.headers.get("Idempotency-Key")).toBeTruthy();
    const body = JSON.parse(start?.body ?? "{}") as { options: Record<string, unknown> };
    expect(body).toMatchObject({ plan_run_id: null, options: { skip_plan_approval: false } });
    // The server's configured number of agents applies unless a person chose one.
    expect(body.options).not.toHaveProperty("max_parallel_tasks");
  });

  it("names the missing endpoint instead of animating anything when runs are not served", async () => {
    stubApi(common([], []));
    renderAt(`/projects/${PROJECT}/office`);
    expect(await screen.findByText("Run status is not served by the API yet")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Backend Developer: Idle" })).toBeInTheDocument();
  });

  it("shows a compact agent overview and the same notices on phones", async () => {
    viewport(390);
    stubApi(common([], ["GET /api/v1/projects/{project_id}/runs"]));
    renderAt(`/projects/${PROJECT}/office`);
    expect(
      await screen.findByText("The agents are waiting for their first run"),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show the office map" })).toBeInTheDocument();
    expect(
      screen.getByRole("progressbar", { name: "Backend Developer progress" }),
    ).toBeInTheDocument();
  });
});

const DEBUG_TASK = {
  ...TASK,
  id: "t2",
  key: "debug-final-1",
  role: "debugging",
  task_type: "debug_failure",
  title: "Fix the failing e2e_tests gate at final",
  status: "failed",
  inserted_cause: "debug",
  is_mandatory: false,
  owned_paths: ["frontend/src/board/**"],
};

const FIXING = {
  run_id: RUN,
  run_no: 1,
  status: "running",
  stage: "fixing",
  headline: "Final check, fix round 1 of 5: REQ-0016 story failing",
  detail:
    "The platform is fixing this by itself: when the fix ends, the check runs again and starts " +
    "the next round if it still fails.",
  tasks: { done: 11, running: 0, left: 0, stopped: 1, total: 12 },
  sprint: 3,
  sprints: 3,
  checkpoint: {
    name: "final",
    label: "Final check",
    status: "debugging",
    round: 1,
    max_rounds: 5,
    failing: ["REQ-0016 story failing"],
  },
  time_left: { seconds: 1500, samples: 11, is_estimate: true, note: "An estimate." },
  managed_tasks: ["debug-final-1"],
};

describe("what the run is doing", () => {
  it("shows the fix round over the office and never offers to retry the platform's fix", async () => {
    stubApi({
      ...common(
        [RUN_BODY],
        [
          "GET /api/v1/projects/{project_id}/runs",
          "GET /api/v1/projects/{project_id}/tasks",
          "GET /api/v1/projects/{project_id}/tasks/{task_id}",
          "GET /api/v1/projects/{project_id}/runs/{run_id}/progress",
          "POST /api/v1/projects/{project_id}/tasks/{task_id}/retry",
        ],
      ),
      [`GET ${BASE}/tasks`]: { status: 200, body: { run_id: RUN, items: [DEBUG_TASK] } },
      [`GET ${BASE}/runs/${RUN}/progress`]: { status: 200, body: FIXING },
      [`GET ${BASE}/tasks/t2`]: {
        status: 200,
        body: {
          ...DEBUG_TASK,
          spec: {},
          read_paths: [],
          condition: null,
          estimate: null,
          tier_hint: null,
          infra_retry_count: 0,
          base_commit: null,
          merged_commit: null,
          last_error: null,
          depends_on: [],
          attempts: [],
        },
      },
    });
    renderAt(`/projects/${PROJECT}/office`);

    const status = await screen.findByRole(
      "region",
      { name: "What the run is doing" },
      { timeout: 15_000 },
    );
    expect(status).toHaveTextContent("Final check, fix round 1 of 5: REQ-0016 story failing");
    expect(status).toHaveTextContent("Tasks: 11 done · 0 running · 0 left · 1 stopped");
    expect(status).toHaveTextContent("About 25m 00s left (estimate)");

    // The card closes to a one-line pill (keeping focus) and the pill opens it again.
    fireEvent.click(within(status).getByRole("button", { name: "Hide what the run is doing" }));
    expect(screen.queryByRole("region", { name: "What the run is doing" })).toBeNull();
    const pill = screen.getByRole("button", { name: /^Show what the run is doing: Fixing/ });
    expect(pill).toHaveFocus();
    fireEvent.click(pill);
    expect(screen.getByRole("region", { name: "What the run is doing" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide what the run is doing" })).toHaveFocus();

    fireEvent.click(await screen.findByRole("button", { name: /^Debugger:/ }));
    const panel = await screen.findByRole("complementary", { name: "Debugger details" });
    fireEvent.click(within(panel).getByRole("tab", { name: "Current task" }));
    expect(
      await within(panel).findByText(
        "The platform manages this fix: the check runs again and starts a new round by itself.",
      ),
    ).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: /Retry task/ })).toBeNull();
  });
});
