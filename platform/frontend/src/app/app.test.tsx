import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";

import { routes } from "@/app/routes";
import { problem, stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const ME = {
  user: {
    id: "01a1a7f7-0000-7000-8000-000000000001",
    email: "ada@example.test",
    display_name: "Ada",
    is_platform_admin: false,
    email_verified_at: null,
    default_organization_id: ORG,
    settings: {},
    created_at: "2026-11-05T10:00:00.000Z",
  },
  organizations: [{ id: ORG, name: "Ada Co", slug: "ada-co", role: "owner" }],
};
const HEALTH = {
  "GET /healthz": { status: 200, body: { status: "ok", service: "api", version: "0.1.0" } },
  "GET /readyz": { status: 200, body: { status: "ready", checks: {} } },
};
const NO_PROJECTS = {
  "GET /api/v1/projects": { status: 200, body: { items: [], next_cursor: null } },
};
const SECRET = "sk-ant-api03-ui-test-0123456789-WXYZ";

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

beforeEach(() => {
  window.localStorage.clear();
});

describe("app shell", () => {
  it("sends signed-out users to sign in, then to where they were going", async () => {
    let signedIn = false;
    const requests = stubApi({
      ...HEALTH,
      ...NO_PROJECTS,
      "GET /api/v1/auth/me": () =>
        signedIn
          ? { status: 200, body: ME }
          : problem(401, "unauthenticated", "Authentication required"),
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return { status: 200, body: { csrf_token: "t", user: ME.user } };
      },
    });
    const router = renderAt("/projects");

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ada@example.test" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "violet-harbour-77" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Projects" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/projects");
    const login = requests.find((r) => r.path === "/api/v1/auth/login");
    expect(JSON.parse(login?.body ?? "{}")).toEqual({
      email: "ada@example.test",
      password: "violet-harbour-77",
    });
  });

  it("shows the API's problem detail when sign-in fails", async () => {
    stubApi({
      "GET /api/v1/auth/me": problem(401, "unauthenticated", "Authentication required"),
      "POST /api/v1/auth/login": problem(
        401,
        "unauthenticated",
        "Authentication required",
        "Invalid email or password",
      ),
    });
    renderAt("/login");
    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "a@b.test" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong-password-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password");
  });

  it("shows real project counts and marks unshipped metrics instead of faking them", async () => {
    stubApi({
      ...HEALTH,
      // The org dashboard (runs, agents, quality rates) is not served yet.
      ...catalogRoute(["GET /api/v1/projects", "GET /api/v1/orgs/{org_id}/usage"]),
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/projects": {
        status: 200,
        body: {
          items: [project("p1", "Shop", "developing"), project("p2", "Blog", "completed")],
          next_cursor: null,
        },
      },
      [`GET /api/v1/orgs/${ORG}/usage`]: {
        status: 200,
        body: {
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
        },
      },
    });
    renderAt("/");
    expect(await screen.findByRole("heading", { name: "Overview" })).toBeInTheDocument();
    expect(screen.getByText(/Welcome back, Ada/)).toBeInTheDocument();
    const kpi = (label: string) => screen.getByRole("region", { name: label });
    await waitFor(() => expect(kpi("Projects")).toHaveTextContent("2"));
    expect(kpi("Active")).toHaveTextContent("1");
    expect(kpi("Completed")).toHaveTextContent("1");
    // Unserved metrics name their endpoint instead of showing numbers.
    expect(
      await screen.findByText(
        /Running agents, failed tasks and the run success rate arrives in P4/,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Running agents" })).not.toBeInTheDocument();
  });

  it("keeps API keys write-only on the providers page", async () => {
    let credentials: unknown[] = [];
    const requests = stubApi({
      "GET /api/v1/auth/me": { status: 200, body: ME },
      [`GET /api/v1/orgs/${ORG}/models/providers`]: {
        status: 200,
        body: { items: [provider()], next_cursor: null },
      },
      [`GET /api/v1/orgs/${ORG}/models/providers/prov-1/credentials`]: () => ({
        status: 200,
        body: { items: credentials, next_cursor: null },
      }),
      [`POST /api/v1/orgs/${ORG}/models/providers/prov-1/credentials`]: () => {
        credentials = [credential()];
        return { status: 201, body: credential() };
      },
    });
    renderAt("/settings/providers");

    const card = (await screen.findByRole("heading", { name: "Anthropic" })).closest("section");
    if (!card) throw new Error("provider card not rendered");
    expect(within(card).getByText("Not configured")).toBeInTheDocument();
    const keyInput = await screen.findByLabelText("API key");
    expect(keyInput).toHaveAttribute("type", "password");
    fireEvent.change(keyInput, { target: { value: SECRET } });
    fireEvent.click(screen.getByRole("button", { name: "Save key" }));

    expect(await screen.findByText("…WXYZ 1a2b3c4d")).toBeInTheDocument();
    const post = requests.find((r) => r.method === "POST");
    expect(JSON.parse(post?.body ?? "{}")).toEqual({ label: "Main key", api_key: SECRET });
    expect(document.body.textContent).not.toContain(SECRET);
    expect(screen.getByRole("button", { name: "Test connection" })).toBeEnabled();
  });
});

function project(id: string, name: string, status: string) {
  return {
    id,
    organization_id: ORG,
    name,
    slug: name.toLowerCase(),
    description: null,
    mode: "build",
    status,
    app_type: null,
    tech_stack: {},
    source_stack: null,
    target_stack: null,
    ai_mode: "balanced",
    autonomy: "supervised",
    visibility: "private",
    settings: {},
    my_role: "maintainer",
    stats: { documents: 0 },
    active_run: null,
    current_version: null,
    last_activity_at: "2026-11-05T10:00:00.000Z",
    created_at: "2026-11-05T10:00:00.000Z",
    updated_at: "2026-11-05T10:00:00.000Z",
  };
}

function provider() {
  return {
    id: "prov-1",
    scope: "organization",
    kind: "anthropic",
    name: "Anthropic",
    base_url: null,
    is_internal_endpoint: false,
    status: "active",
    config: {},
    connection_status: "not_configured",
    credential_id: null,
    last_tested_at: null,
    created_at: "2026-11-05T10:00:00.000Z",
    updated_at: "2026-11-05T10:00:00.000Z",
  };
}

function credential() {
  return {
    id: "cred-1",
    provider_id: "prov-1",
    label: "Main key",
    fingerprint: "…WXYZ 1a2b3c4d",
    status: "untested",
    connection_status: "untested",
    last_tested_at: null,
    last_error: null,
    last_latency_ms: null,
    created_by: ME.user.id,
    created_at: "2026-11-05T10:00:00.000Z",
    rotated_at: null,
  };
}
