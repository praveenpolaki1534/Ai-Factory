import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { routes } from "@/app/routes";
import { stubApi } from "@/test/api-stub";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const OTHER = "01a1a7f7-3080-74e4-9f43-0337523400b2";
const ME = {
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
  organizations: [
    { id: ORG, name: "Ada Co", slug: "ada-co", role: "owner" },
    { id: OTHER, name: "Side Co", slug: "side-co", role: "member" },
  ],
};
// Built at runtime so secret scanners do not flag a token-shaped literal in the repo.
const PLAIN = `aifp_pat_${"AbCdEf0123456789-_".repeat(2)}AbCdEfG`;

function token(overrides: Record<string, unknown> = {}) {
  return {
    id: "01a1a7f7-0000-7000-8000-0000000000t1",
    name: "CI deploy",
    token_prefix: "aifp_pat_AbCdEf",
    scopes: ["write"],
    organization: { id: ORG, name: "Ada Co", slug: "ada-co" },
    expires_at: "2026-12-05T10:00:00.000Z",
    expired: false,
    last_used_at: null,
    last_used_ip: null,
    created_at: "2026-11-05T10:00:00.000Z",
    ...overrides,
  };
}

function renderTokens() {
  const router = createMemoryRouter(routes, { initialEntries: ["/settings/tokens"] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return client;
}

beforeEach(() => {
  window.localStorage.clear();
});

describe("API tokens page", () => {
  it("creates a token, shows it once, and never lists the secret", async () => {
    let created = false;
    const requests = stubApi({
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/auth/tokens": () => ({
        status: 200,
        body: { items: created ? [token()] : [], next_cursor: null },
      }),
      "POST /api/v1/auth/tokens": () => {
        created = true;
        return { status: 201, body: { ...token(), token: PLAIN } };
      },
    });
    const client = renderTokens();

    expect(await screen.findByText("No tokens yet")).toBeInTheDocument();
    const form = within(screen.getByRole("form", { name: "Create a token" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "CI deploy" } });
    fireEvent.change(form.getByLabelText("Organization"), { target: { value: OTHER } });
    fireEvent.click(form.getByRole("radio", { name: /Read and write/ }));
    fireEvent.change(form.getByLabelText("Expires after"), { target: { value: "90" } });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));

    const field = await screen.findByLabelText("New API token");
    expect(field).toHaveValue(PLAIN);
    expect(screen.getByRole("status")).toHaveTextContent("only time it is shown");
    const post = requests.find((r) => r.method === "POST" && r.path === "/api/v1/auth/tokens");
    expect(JSON.parse(post?.body ?? "{}")).toEqual({
      name: "CI deploy",
      organization_id: OTHER,
      scopes: ["write"],
      expires_in_days: 90,
    });

    // The list shows the prefix only, and the secret is not kept in the query/mutation caches.
    const row = await screen.findByRole("row", { name: /CI deploy/ });
    expect(within(row).getByText("aifp_pat_AbCdEf…")).toBeInTheDocument();
    expect(within(row).getByText("Read and write")).toBeInTheDocument();
    expect(
      JSON.stringify(
        client
          .getQueryCache()
          .getAll()
          .map((q) => q.state.data),
      ),
    ).not.toContain(PLAIN);
    expect(
      JSON.stringify(
        client
          .getMutationCache()
          .getAll()
          .map((m) => m.state.data),
      ),
    ).not.toContain(PLAIN);

    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByDisplayValue(PLAIN)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create token" })).toBeInTheDocument();
  });

  it("revokes after confirmation and marks expired tokens", async () => {
    let revoked = false;
    const requests = stubApi({
      "GET /api/v1/auth/me": { status: 200, body: ME },
      "GET /api/v1/auth/tokens": () => ({
        status: 200,
        body: {
          items: revoked
            ? [token({ id: "t2", name: "Old", expired: true, scopes: ["read"] })]
            : [token(), token({ id: "t2", name: "Old", expired: true, scopes: ["read"] })],
          next_cursor: null,
        },
      }),
      "DELETE /api/v1/auth/tokens/01a1a7f7-0000-7000-8000-0000000000t1": () => {
        revoked = true;
        return { status: 204 };
      },
    });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    renderTokens();

    const old = await screen.findByRole("row", { name: /Old/ });
    expect(within(old).getByText("Expired")).toBeInTheDocument();
    expect(within(old).getByText("Read only")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Revoke CI deploy" }));
    await waitFor(() => {
      expect(screen.queryByRole("row", { name: /CI deploy/ })).not.toBeInTheDocument();
    });
    expect(confirm).toHaveBeenCalledWith('Revoke "CI deploy"? Anything using it stops working.');
    expect(requests.some((r) => r.method === "DELETE")).toBe(true);
  });
});
