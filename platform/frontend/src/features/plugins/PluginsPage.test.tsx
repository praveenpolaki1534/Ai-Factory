import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";

import { routes } from "@/app/routes";
import { parseManifest } from "@/features/plugins/plugins";
import { stubApi } from "@/test/api-stub";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const PATH = `/api/v1/orgs/${ORG}/plugins`;
const PROVIDERS = {
  [`GET /api/v1/orgs/${ORG}/models/providers`]: {
    status: 200,
    body: { items: [], next_cursor: null },
  },
};
// Built at runtime so secret scanners do not flag a token-shaped literal in the repo.
const TOKEN = `tok_${"q".repeat(28)}`;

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

const MANIFEST = {
  name: "tickets",
  version: "1.0.0",
  mcp: { url: "https://mcp.tickets.example/mcp", roles: ["backend_dev"], tools: ["lookup"] },
};

function plugin(overrides: Record<string, unknown> = {}) {
  return {
    id: "01a1a7f7-0000-7000-8000-0000000000c1",
    name: "tickets",
    version: 1,
    manifest: { ...MANIFEST, mcp: { ...MANIFEST.mcp, discovered: [{ name: "lookup" }] } },
    sha256: "cd".repeat(32),
    hosts: ["mcp.tickets.example"],
    status: "scanned",
    scan: { verdict: "clean", findings: [] },
    has_token: true,
    token_fingerprint: "…qqqq 1a2b3c4d",
    tools: ["plugin.tickets.lookup"],
    created_by: null,
    created_at: "2026-11-21T10:00:00.000Z",
    activated_by: null,
    activated_at: null,
    retired_at: null,
    ...overrides,
  };
}

function renderPage() {
  const router = createMemoryRouter(routes, { initialEntries: ["/settings/plugins"] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
});

describe("Plugins page", () => {
  it("installs a manifest with a token, shows its tools and server, and activates it", async () => {
    let items: ReturnType<typeof plugin>[] = [];
    const requests = stubApi({
      ...PROVIDERS,
      "GET /api/v1/auth/me": { status: 200, body: me("admin") },
      [`GET ${PATH}`]: () => ({ status: 200, body: { items } }),
      [`POST ${PATH}`]: () => {
        items = [plugin()];
        return { status: 201, body: items[0] };
      },
      [`POST ${PATH}/01a1a7f7-0000-7000-8000-0000000000c1/activate`]: () => {
        items = [plugin({ status: "active", activated_at: "2026-11-21T10:05:00.000Z" })];
        return { status: 200, body: items[0] };
      },
    });
    renderPage();

    expect(await screen.findByText("No plugins yet")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Paste a manifest" }));
    const form = within(screen.getByRole("form", { name: "Install a plugin" }));
    const install = form.getByRole("button", { name: "Check and install" });
    fireEvent.change(form.getByLabelText("Manifest"), { target: { value: "{not json" } });
    expect(install).toBeDisabled();
    expect(form.getByText(/Not valid JSON/)).toBeVisible();
    fireEvent.change(form.getByLabelText("Manifest"), {
      target: { value: JSON.stringify(MANIFEST) },
    });
    fireEvent.change(form.getByLabelText("Endpoint token (optional)"), {
      target: { value: TOKEN },
    });
    fireEvent.click(install);
    expect(await screen.findByText(/Installed tickets v1 with 1 tool/)).toBeVisible();
    const sent = requests.find((r) => r.method === "POST" && r.path === PATH);
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({ manifest: MANIFEST, token: TOKEN });
    // The token is sealed by the server; the form that held it is gone.
    expect(screen.queryByRole("form", { name: "Install a plugin" })).toBeNull();

    const row = await screen.findByRole("listitem", { name: "tickets version 1" });
    expect(within(row).getByText("plugin.tickets.lookup")).toBeVisible();
    expect(within(row).getByText("https://mcp.tickets.example/mcp")).toBeVisible();
    expect(within(row).getByText("token, sealed (…qqqq 1a2b3c4d)")).toBeVisible();
    expect(within(row).queryByText(TOKEN)).toBeNull();
    fireEvent.click(within(row).getByRole("button", { name: /Activate/ }));
    await waitFor(() => {
      expect(within(row).getByText("active")).toBeVisible();
    });
  });

  it("shows why a blocked version can never be activated", async () => {
    stubApi({
      ...PROVIDERS,
      "GET /api/v1/auth/me": { status: 200, body: me("owner") },
      [`GET ${PATH}`]: {
        status: 200,
        body: {
          items: [
            plugin({
              status: "blocked",
              has_token: false,
              token_fingerprint: null,
              scan: {
                verdict: "critical",
                findings: [
                  { severity: "CRITICAL", description: "Instruction override", line: 3, match: "" },
                ],
              },
            }),
          ],
        },
      },
    });
    renderPage();
    // The card says where the plugin stands; its versions open beside the page.
    const open = await screen.findByRole("button", { name: "Open tickets" });
    expect(within(open).getByText("Blocked")).toBeVisible();
    fireEvent.click(open);
    const row = await screen.findByRole("listitem", { name: "tickets version 1" });
    expect(within(row).getByText(/Blocked: Instruction override \(line 3\)/)).toBeVisible();
    expect(within(row).getByText(/can never be switched on/)).toBeVisible();
    expect(within(row).queryByRole("button", { name: /Activate/ })).toBeNull();
    expect(within(row).getByText("none", { selector: "dd" })).toBeVisible();
  });

  it("reads a pasted manifest", () => {
    expect(parseManifest("")).toEqual({ ok: false, error: "Paste the manifest" });
    expect(parseManifest("[1]")).toEqual({ ok: false, error: "The manifest is a JSON object" });
    expect(parseManifest('{"name": "x"}')).toEqual({ ok: true, manifest: { name: "x" } });
  });
});
