import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { IntegrationsPage } from "@/features/integrations/IntegrationsPage";
import { WorkItemsPage } from "@/features/integrations/WorkItemsPage";
import { problem, stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";
import { WithSession } from "@/test/session";
import { TEST_ORG, type TestRole } from "@/test/session-value";

const ORG_OPS = [
  "GET /api/v1/orgs/{org_id}/integrations",
  "POST /api/v1/orgs/{org_id}/integrations",
  "POST /api/v1/orgs/{org_id}/integrations/{connection_id}/check",
  "DELETE /api/v1/orgs/{org_id}/integrations/{connection_id}",
];
const PROJECT_OPS = [
  ...ORG_OPS,
  "GET /api/v1/projects/{project_id}/integration",
  "PUT /api/v1/projects/{project_id}/integration",
  "POST /api/v1/projects/{project_id}/integration/pull",
  "GET /api/v1/projects/{project_id}/integration/items",
  "GET /api/v1/projects/{project_id}/integration/history",
  "POST /api/v1/projects/{project_id}/features",
  "GET /api/v1/projects/{project_id}/integration/exportable",
  "POST /api/v1/projects/{project_id}/integration/export",
  "POST /api/v1/projects/{project_id}/integration/webhook",
  "DELETE /api/v1/projects/{project_id}/integration/webhook",
  "POST /api/v1/projects/{project_id}/integration/webhook/register",
];
const CONNECTIONS = `/api/v1/orgs/${TEST_ORG}/integrations`;
// Built at runtime so secret scanners do not flag a token-shaped literal.
const TOKEN = `ATATT3x${"y".repeat(24)}`;

function connection(overrides: Record<string, unknown> = {}) {
  return {
    id: "c1",
    provider: "jira",
    name: "Jira Cloud",
    base_url: "https://acme.atlassian.net",
    username: "mia@acme.test",
    status: "connected",
    error: null,
    account: { id: "a1", name: "Mia" },
    resources: [{ id: "100", name: "HRMS", key: "HR", kind: "project" }],
    token_fingerprint: "…yyyy 1a2b3c4d",
    created_by: null,
    created_at: "2026-11-21T10:00:00Z",
    checked_at: "2026-11-21T10:00:05Z",
    ...overrides,
  };
}

function renderAt(path: string, pattern: string, page: ReactNode, role: TestRole = "owner") {
  const router = createMemoryRouter(
    [
      { path: pattern, element: <WithSession role={role}>{page}</WithSession> },
      { path: "*", element: <p>elsewhere</p> },
    ],
    { initialEntries: [path] },
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

describe("Settings → Integrations", () => {
  it("connects Jira with a write-only token and shows the worker's check", async () => {
    let created = false;
    const requests = stubApi({
      ...catalogRoute(ORG_OPS),
      [`GET ${CONNECTIONS}`]: () => ({
        status: 200,
        body: { items: created ? [connection({ status: "checking", resources: [] })] : [] },
      }),
      [`POST ${CONNECTIONS}`]: () => {
        created = true;
        return { status: 201, body: connection({ status: "checking", resources: [] }) };
      },
    });
    renderAt("/settings/integrations", "/settings/integrations", <IntegrationsPage />);
    expect(await screen.findByText("No connections yet")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Site URL"), {
      target: { value: "https://acme.atlassian.net" },
    });
    fireEvent.change(screen.getByLabelText("Account e-mail"), {
      target: { value: "mia@acme.test" },
    });
    const token = screen.getByLabelText("Token");
    expect(token).toHaveAttribute("type", "password");
    fireEvent.change(token, { target: { value: TOKEN } });
    fireEvent.click(screen.getByRole("button", { name: /Connect/ }));
    const list = await screen.findByRole("list", { name: "Connections" });
    expect(within(list).getByText("Checking…")).toBeInTheDocument();
    const sent = requests.find((r) => r.method === "POST");
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({
      provider: "jira",
      name: null,
      base_url: "https://acme.atlassian.net",
      username: "mia@acme.test",
      token: TOKEN,
    });
    expect(screen.getByLabelText("Token")).toHaveValue(""); // never kept once sent
  });

  it("asks only for what each tool needs", async () => {
    stubApi({
      ...catalogRoute(ORG_OPS),
      [`GET ${CONNECTIONS}`]: { status: 200, body: { items: [] } },
    });
    renderAt("/settings/integrations", "/settings/integrations", <IntegrationsPage />);
    const tool = await screen.findByLabelText("Tool");
    fireEvent.change(tool, { target: { value: "linear" } });
    expect(screen.queryByLabelText("Site URL")).toBeNull();
    expect(screen.queryByLabelText("Account e-mail")).toBeNull();
    fireEvent.change(tool, { target: { value: "trello" } });
    expect(screen.getByLabelText("API key")).toBeInTheDocument();
    fireEvent.change(tool, { target: { value: "azure_devops" } });
    expect(screen.getByLabelText("Organization URL")).toBeInTheDocument();
    fireEvent.change(tool, { target: { value: "jira_dc" } });
    expect(screen.getByLabelText("Jira base URL")).toBeInTheDocument();
    expect(screen.queryByLabelText("Account e-mail")).toBeNull(); // a personal access token
    expect(screen.getByText(/operator must allow private addresses/)).toBeInTheDocument();
  });

  it("shows why a check failed, and lets members only look", async () => {
    stubApi({
      ...catalogRoute(ORG_OPS),
      [`GET ${CONNECTIONS}`]: {
        status: 200,
        body: {
          items: [
            connection({
              status: "failed",
              error: "the provider refused the credential (401): check the token and its access",
            }),
          ],
        },
      },
    });
    renderAt("/settings/integrations", "/settings/integrations", <IntegrationsPage />, "member");
    expect(await screen.findByRole("alert")).toHaveTextContent("refused the credential (401)");
    expect(screen.queryByRole("button", { name: /Check again/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Connect/ })).toBeNull();
  });
});

const PROJECT = "p1";
const BASE = `/api/v1/projects/${PROJECT}`;
const BOUND = {
  bound: true,
  id: "b1",
  connection_id: "c1",
  provider: "jira",
  connection_name: "Jira Cloud",
  connection_status: "connected",
  resource_id: "100",
  resource_name: "HRMS",
  states: [
    { id: "1", name: "To Do", category: "todo" },
    { id: "3", name: "In Progress", category: "in_progress" },
    { id: "5", name: "In Review", category: "in_review" },
    { id: "4", name: "Done", category: "done" },
  ],
  status_map: { planned: "1", in_progress: "3", in_review: "5", done: "4" },
  last_pulled_at: "2026-11-21T10:01:00Z",
  items: 2,
};

function item(key: string, title: string, overrides: Record<string, unknown> = {}) {
  return {
    id: `i-${key}`,
    key,
    url: `https://acme.atlassian.net/browse/${key}`,
    item_type: "story",
    title,
    status: "To Do",
    quarantined: false,
    scan: { verdict: "clean" },
    requirement_id: `r-${key}`,
    req_key: "US-0001",
    last_run_id: null,
    updated_at: "2026-11-21T10:01:00Z",
    ...overrides,
  };
}

function projectRoutes(binding: unknown, role = "editor") {
  return {
    ...catalogRoute(PROJECT_OPS),
    [`GET ${BASE}`]: {
      status: 200,
      body: { id: PROJECT, name: "HRMS", status: "completed", mode: "extend", my_role: role },
    },
    [`GET ${CONNECTIONS}`]: { status: 200, body: { items: [connection()] } },
    [`GET ${BASE}/integration`]: { status: 200, body: binding },
    [`GET ${BASE}/integration/exportable`]: { status: 200, body: { items: [] } },
    [`GET ${BASE}/integration/items`]: {
      status: 200,
      body: {
        items: [
          item("HR-7", "Performance reviews"),
          item("HR-9", "Sneaky", {
            quarantined: true,
            req_key: null,
            requirement_id: null,
            scan: { verdict: "critical" },
          }),
        ],
      },
    },
    [`GET ${BASE}/integration/history`]: {
      status: 200,
      body: {
        items: [
          {
            id: "s2",
            action: "transition",
            outcome: "ok",
            external_item_id: "i-HR-7",
            item_key: "HR-7",
            run_id: "r1",
            state: "3",
            detail: {},
            error: null,
            created_at: "2026-11-21T10:05:00Z",
          },
          {
            id: "s3",
            action: "comment",
            outcome: "ok",
            external_item_id: "i-HR-8",
            item_key: "HR-8",
            run_id: null,
            state: "rejected",
            detail: {},
            error: null,
            created_at: "2026-11-21T10:06:00Z",
          },
          {
            id: "s1",
            action: "pull",
            outcome: "ok",
            external_item_id: null,
            item_key: null,
            run_id: null,
            state: null,
            detail: { items: 2, created: 1, updated: 0, held: 1 },
            error: null,
            created_at: "2026-11-21T10:01:00Z",
          },
        ],
      },
    },
  };
}

describe("Work Items", () => {
  it("binds the project to a board the connection reaches", async () => {
    const requests = stubApi({
      ...projectRoutes({ bound: false }),
      [`PUT ${BASE}/integration`]: { status: 200, body: BOUND },
    });
    renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    const board = await screen.findByLabelText("Project or board");
    const bind = screen.getByRole("button", { name: /Bind and pull/ });
    expect(bind).toBeDisabled();
    fireEvent.change(board, { target: { value: "100" } });
    fireEvent.click(bind);
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PUT")).toBe(true);
    });
    const put = requests.find((r) => r.method === "PUT");
    expect(JSON.parse(put?.body ?? "{}")).toEqual({ connection_id: "c1", resource_id: "100" });
  });

  it("builds selected items as a feature, and never a held one", async () => {
    const requests = stubApi({
      ...projectRoutes(BOUND),
      [`POST ${BASE}/features`]: { status: 202, body: { id: "run1" } },
    });
    const router = renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    const table = await screen.findByRole("region", { name: "Items" });
    expect(within(table).getByText("Held: possible prompt injection")).toBeInTheDocument();
    expect(within(table).getByLabelText("Select HR-9")).toBeDisabled();
    fireEvent.click(within(table).getByLabelText("Select HR-7"));
    fireEvent.click(within(table).getByRole("button", { name: "Build 1 as a feature" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe(`/projects/${PROJECT}/office`);
    });
    const started = requests.find((r) => r.method === "POST" && r.path.endsWith("/features"));
    expect(JSON.parse(started?.body ?? "{}")).toMatchObject({
      description: "Build this item:\n- HR-7: Performance reviews",
      external_item_ids: ["i-HR-7"],
    });
    expect(started?.headers.get("Idempotency-Key")).toBeTruthy();
  });

  it("shows the mapping and the history in the tool's own words", async () => {
    stubApi(projectRoutes(BOUND));
    renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    const history = await screen.findByRole("region", { name: "History" });
    expect(within(history).getByText(/Moved HR-7 to In Progress/)).toBeInTheDocument();
    expect(within(history).getByText(/Commented on HR-8: rejected here/)).toBeInTheDocument();
    expect(
      within(history).getByText(/Pulled 2 items: 1 new, 0 changed, 1 held/),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("In review (when the run completes)")).toHaveValue("5");
  });

  it("sends the project's own stories to the tool", async () => {
    let sent = false;
    const requests = stubApi({
      ...projectRoutes({ ...BOUND, auto_pull_minutes: 30 }),
      [`GET ${BASE}/integration/exportable`]: () => ({
        status: 200,
        body: {
          items: sent
            ? []
            : [
                {
                  id: "r9",
                  req_key: "US-0009",
                  kind: "user_story",
                  title: "Leave balances",
                  criteria: 2,
                },
              ],
        },
      }),
      [`POST ${BASE}/integration/export`]: () => {
        sent = true;
        return { status: 202, body: { queued: 1 } };
      },
    });
    renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    expect(await screen.findByText(/pulled again every 30 minutes/)).toBeInTheDocument();
    const section = await screen.findByRole("region", { name: "Send stories" });
    expect(within(section).getByText("2 criteria")).toBeInTheDocument();
    const button = within(section).getByRole("button", { name: "Send 0 to Jira Cloud" });
    expect(button).toBeDisabled();
    fireEvent.click(within(section).getByLabelText("Send US-0009"));
    fireEvent.click(within(section).getByRole("button", { name: "Send 1 to Jira Cloud" }));
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Send stories" })).toBeNull();
    });
    const post = requests.find((r) => r.method === "POST" && r.path.endsWith("/export"));
    expect(JSON.parse(post?.body ?? "{}")).toEqual({ requirement_ids: ["r9"] });
  });

  it("makes a webhook URL, shows it once and says how the tool takes it", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    let made = false;
    const hook = `http://testserver/api/v1/integrations/webhooks/${PROJECT}/${"s".repeat(43)}`;
    stubApi({
      ...projectRoutes(BOUND),
      [`GET ${BASE}/integration`]: () => ({
        status: 200,
        body: made
          ? { ...BOUND, webhook_created_at: "2026-11-22T10:00:00Z", webhook_calls: 0 }
          : BOUND,
      }),
      [`POST ${BASE}/integration/webhook`]: () => {
        made = true;
        return { status: 201, body: { url: hook, created_at: "2026-11-22T10:00:00Z" } };
      },
    });
    renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    const panel = await screen.findByRole("region", { name: "Instant updates" });
    expect(within(panel).getByText(/must be reachable from the internet/)).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: "Make a webhook URL" }));
    expect(await within(panel).findByLabelText("Webhook URL")).toHaveValue(hook);
    expect(within(panel).getByText(/Settings → System → WebHooks/)).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: /Copy/ }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(hook);
    });
    expect(await within(panel).findByRole("button", { name: /Copied/ })).toBeInTheDocument();
    expect(await within(panel).findByText(/No call yet/)).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Make a new URL" })).toBeInTheDocument();
  });

  it("registers the webhook in the tool, or says why it could not", async () => {
    let asked = 0;
    stubApi({
      ...projectRoutes(BOUND),
      [`GET ${BASE}/integration`]: () => ({
        status: 200,
        body:
          asked === 0
            ? BOUND
            : asked === 1
              ? {
                  ...BOUND,
                  webhook_created_at: "2026-11-23T10:00:00Z",
                  webhook_registered: true,
                  webhook_registered_at: "2026-11-23T10:00:01Z",
                  webhook_calls: 0,
                }
              : { ...BOUND, webhook_error: "the provider refused the credential (403)" },
      }),
      [`POST ${BASE}/integration/webhook/register`]: () => {
        asked += 1;
        return { status: 202, body: { queued: true } };
      },
    });
    renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    const panel = await screen.findByRole("region", { name: "Instant updates" });
    fireEvent.click(within(panel).getByRole("button", { name: "Register it in Jira Cloud" }));
    expect(await within(panel).findByText(/Registered in Jira Cloud/)).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: "Register it in Jira Cloud" }));
    expect(await within(panel).findByRole("alert")).toHaveTextContent(
      "Jira Cloud did not take the webhook: the provider refused the credential (403)",
    );
  });

  it("says how often the tool calls", async () => {
    stubApi(
      projectRoutes({
        ...BOUND,
        webhook_created_at: "2026-11-22T10:00:00Z",
        last_webhook_at: "2026-11-22T11:00:00Z",
        webhook_calls: 2,
      }),
    );
    renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    const panel = await screen.findByRole("region", { name: "Instant updates" });
    expect(within(panel).getByText(/2 calls, the last/)).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Turn off" })).toBeInTheDocument();
  });

  it("lets viewers look without acting", async () => {
    stubApi(projectRoutes(BOUND, "viewer"));
    renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    expect(await screen.findByRole("region", { name: "Items" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Pull now/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /as a feature/ })).toBeNull();
    expect(screen.getByLabelText("Select HR-7")).toBeDisabled();
  });

  it("explains what to do with no connected tool", async () => {
    stubApi({
      ...projectRoutes({ bound: false }),
      [`GET ${CONNECTIONS}`]: { status: 200, body: { items: [] } },
    });
    renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    expect(await screen.findByText("No connected tool")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Settings → Integrations/ })).toHaveAttribute(
      "href",
      "/settings/integrations",
    );
  });

  it("says when the binding is refused", async () => {
    stubApi({
      ...projectRoutes({ bound: false }),
      [`PUT ${BASE}/integration`]: problem(
        409,
        "invalid_state_transition",
        "Conflict",
        "The connection is not connected yet",
      ),
    });
    renderAt(
      `/projects/${PROJECT}/work-items`,
      "/projects/:projectId/work-items",
      <WorkItemsPage />,
    );
    fireEvent.change(await screen.findByLabelText("Project or board"), {
      target: { value: "100" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Bind and pull/ }));
    expect(await screen.findByText(/not connected yet/)).toBeInTheDocument();
  });
});
