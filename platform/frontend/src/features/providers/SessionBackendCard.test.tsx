import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";

import { routes } from "@/app/routes";
import { stubApi } from "@/test/api-stub";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";

function me(role: string) {
  return {
    user: {
      id: "01a1a7f7-0000-7000-8000-000000000001",
      email: "ada@example.test",
      display_name: "Ada",
      is_platform_admin: false,
      email_verified_at: "2026-11-05T10:00:00.000Z",
      default_organization_id: ORG,
      settings: {},
      created_at: "2026-11-05T10:00:00.000Z",
    },
    organizations: [{ id: ORG, name: "Ada Co", slug: "ada-co", role }],
  };
}

function session(overrides: Record<string, unknown> = {}) {
  return {
    offered: true,
    enabled: true,
    state: "signed_in",
    auth: "login",
    account: "builder@example.test",
    organization: "Example Team",
    subscription: "max",
    login_expires_at: "2026-12-16T02:38:35.000Z",
    model: null,
    detail: null,
    ...overrides,
  };
}

function renderProviders() {
  const router = createMemoryRouter(routes, { initialEntries: ["/settings/providers"] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

const PROVIDERS = { status: 200, body: { items: [], next_cursor: null } };

beforeEach(() => {
  window.localStorage.clear();
});

describe("Claude session on the providers page", () => {
  it("shows the signed-in account and lets an owner switch back to the provider key", async () => {
    const requests = stubApi({
      "GET /api/v1/auth/me": { status: 200, body: me("owner") },
      [`GET /api/v1/orgs/${ORG}/models/providers`]: PROVIDERS,
      [`GET /api/v1/orgs/${ORG}/models/session`]: { status: 200, body: session() },
      [`PUT /api/v1/orgs/${ORG}/models/session`]: {
        status: 200,
        body: session({ enabled: false }),
      },
    });
    renderProviders();

    expect(await screen.findByRole("heading", { name: "Claude session" })).toBeVisible();
    expect(screen.getByText("Signed in")).toBeVisible();
    expect(screen.getByText("builder@example.test · Example Team")).toBeVisible();
    expect(screen.getByText("max")).toBeVisible();
    const toggle = screen.getByRole("switch", { name: "Build with the Claude session" });
    expect(toggle).toHaveAttribute("aria-checked", "true");

    fireEvent.click(toggle);
    expect(await screen.findByText(/every task uses the provider key/)).toBeVisible();
    expect(toggle).toHaveAttribute("aria-checked", "false");
    const put = requests.find((r) => r.method === "PUT");
    expect(JSON.parse(put?.body ?? "{}")).toEqual({ enabled: false });
  });

  it("tells how to sign in when the server has no login, and re-checks on request", async () => {
    const requests = stubApi({
      "GET /api/v1/auth/me": { status: 200, body: me("owner") },
      [`GET /api/v1/orgs/${ORG}/models/providers`]: PROVIDERS,
      [`GET /api/v1/orgs/${ORG}/models/session`]: {
        status: 200,
        body: session({ state: "signed_out", auth: null, account: null, subscription: null }),
      },
      [`POST /api/v1/orgs/${ORG}/models/session/check`]: { status: 200, body: session() },
    });
    renderProviders();

    expect(await screen.findByText("Not signed in")).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent("claude login");
    fireEvent.click(screen.getByRole("button", { name: "Check sign-in" }));
    expect(await screen.findByText("Signed in")).toBeVisible();
    expect(requests.some((r) => r.method === "POST" && r.path.endsWith("/session/check"))).toBe(
      true,
    );
  });

  it("is read-only for a member and explains a deployment without sessions", async () => {
    stubApi({
      "GET /api/v1/auth/me": { status: 200, body: me("member") },
      [`GET /api/v1/orgs/${ORG}/models/providers`]: PROVIDERS,
      [`GET /api/v1/orgs/${ORG}/models/session`]: {
        status: 200,
        body: session({ offered: false, enabled: false, state: "not_offered", auth: null }),
      },
    });
    renderProviders();

    expect(await screen.findByText("Not set up")).toBeVisible();
    expect(screen.getByText(/builds with provider keys only/)).toBeVisible();
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Check sign-in" })).not.toBeInTheDocument();
  });
});
