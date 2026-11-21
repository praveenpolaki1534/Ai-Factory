import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";

import { routes } from "@/app/routes";
import { stubApi } from "@/test/api-stub";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const PATH = `/api/v1/orgs/${ORG}/playbooks`;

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

function playbook(overrides: Record<string, unknown> = {}) {
  return {
    id: "01a1a7f7-0000-7000-8000-0000000000a1",
    role: "backend_dev",
    name: "conventions",
    version: 1,
    content: "Use snake_case for Python names.",
    sha256: "ab".repeat(32),
    status: "scanned",
    scan: { verdict: "clean", findings: [] },
    created_by: null,
    created_at: "2026-11-21T10:00:00.000Z",
    activated_by: null,
    activated_at: null,
    retired_at: null,
    ...overrides,
  };
}

const DEFINITIONS = {
  items: [
    {
      role: "backend_dev",
      name: "Backend developer",
      description: "Builds the API.",
      role_kind: "builder",
      default_tier: "t2_balanced",
      default_effort: null,
      max_tool_turns: 40,
      allowed_tools: [],
    },
    {
      role: "orchestrator",
      name: "Orchestrator",
      description: "Plans the work.",
      role_kind: "planner",
      default_tier: "t3_reasoning",
      default_effort: null,
      max_tool_turns: 10,
      allowed_tools: [],
    },
  ],
};

function renderPage() {
  const router = createMemoryRouter(routes, { initialEntries: ["/settings/playbooks"] });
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

describe("Playbooks page", () => {
  it("writes a version, shows its scan, and activates it once warnings are acknowledged", async () => {
    let items = [
      playbook({
        id: "01a1a7f7-0000-7000-8000-0000000000b1",
        name: "setup",
        status: "blocked",
        scan: {
          verdict: "critical",
          findings: [
            { severity: "CRITICAL", description: "Instruction override", line: 1, match: "x" },
          ],
        },
      }),
    ];
    const requests = stubApi({
      "GET /api/v1/auth/me": { status: 200, body: me("owner") },
      "GET /api/v1/agents/definitions": { status: 200, body: DEFINITIONS },
      [`GET ${PATH}`]: () => ({ status: 200, body: { items } }),
      [`POST ${PATH}`]: () => {
        const created = playbook({
          scan: {
            verdict: "warning",
            findings: [
              { severity: "WARNING", description: "Runs an install", line: 2, match: "pip" },
            ],
          },
        });
        items = [...items, created];
        return { status: 201, body: created };
      },
      [`POST ${PATH}/01a1a7f7-0000-7000-8000-0000000000a1/activate`]: () => {
        items = items.map((p) => (p.name === "conventions" ? { ...p, status: "active" } : p));
        return { status: 200, body: items[1] };
      },
    });
    renderPage();

    // A blocked version says why and offers no switch.
    const blocked = await screen.findByRole("listitem", { name: "setup version 1" });
    expect(within(blocked).getByText(/Blocked: Instruction override \(line 1\)/)).toBeVisible();
    expect(within(blocked).queryByRole("button", { name: /Activate/ })).toBeNull();

    const form = within(screen.getByRole("form", { name: "Add a playbook version" }));
    await waitFor(() => {
      expect(form.getByRole("option", { name: "Orchestrator (orchestrator)" })).toBeInTheDocument();
    });
    fireEvent.change(form.getByLabelText("Agent role"), { target: { value: "backend_dev" } });
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "conventions" } });
    fireEvent.change(form.getByLabelText("Instructions"), {
      target: { value: "Use snake_case.\nRun pip install first." },
    });
    fireEvent.click(form.getByRole("button", { name: "Check and save" }));
    expect(await screen.findByText(/it has warnings to read/)).toBeVisible();
    const sent = requests.find((r) => r.method === "POST" && r.path === PATH);
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({
      role: "backend_dev",
      name: "conventions",
      content: "Use snake_case.\nRun pip install first.",
    });

    // Warnings must be acknowledged before the version can be activated.
    const row = await screen.findByRole("listitem", { name: "conventions version 1" });
    const activate = within(row).getByRole("button", { name: /Activate/ });
    expect(activate).toBeDisabled();
    fireEvent.click(within(row).getByRole("checkbox"));
    expect(activate).toBeEnabled();
    fireEvent.click(activate);
    await waitFor(() => {
      expect(within(row).getByText("active")).toBeVisible();
    });
    const call = requests.find((r) => r.path.endsWith("/activate"));
    expect(JSON.parse(call?.body ?? "{}")).toEqual({ acknowledge_warnings: true });
  });

  it("is read-only for a member", async () => {
    stubApi({
      "GET /api/v1/auth/me": { status: 200, body: me("member") },
      [`GET ${PATH}`]: { status: 200, body: { items: [playbook({ status: "active" })] } },
    });
    renderPage();
    const row = await screen.findByRole("listitem", { name: "conventions version 1" });
    expect(within(row).getByText("active")).toBeVisible();
    expect(within(row).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("form", { name: "Add a playbook version" })).toBeNull();
  });
});
