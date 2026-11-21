import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { routes } from "@/app/routes";
import { stubApi } from "@/test/api-stub";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const GONE = "01a1a7f7-3080-74e4-9f43-0337523400d1";

function me(admin: boolean) {
  return {
    user: {
      id: "01a1a7f7-0000-7000-8000-000000000001",
      email: "root@example.test",
      display_name: "Root",
      is_platform_admin: admin,
      email_verified_at: "2026-11-05T10:00:00.000Z",
      default_organization_id: ORG,
      settings: {},
      created_at: "2026-11-05T10:00:00.000Z",
    },
    organizations: [{ id: ORG, name: "Ops", slug: "ops", role: "owner" }],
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
}

beforeEach(() => {
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("Integrity checks page", () => {
  it("shows each check's latest run, its facts and its findings", async () => {
    stubApi({
      "GET /api/v1/auth/me": { status: 200, body: me(true) },
      "GET /api/v1/admin/integrity": {
        status: 200,
        body: {
          items: [
            {
              kind: "audit_chain",
              status: "ok",
              summary: { chains: 3, entries: 120, anonymised: 4, breaks: 0, broken_chains: 0 },
              findings: [],
              started_at: "2026-11-21T02:00:00.000Z",
              finished_at: "2026-11-21T02:00:05.000Z",
            },
            {
              kind: "audit_anchors",
              status: "findings",
              summary: {
                anchors: ["2026-11-21", "2026-11-20"],
                chains_checked: 6,
                pruned: 0,
                problems: 1,
                written: null,
                findings_total: 1,
              },
              findings: [
                {
                  anchor: "2026-11-20",
                  chain_key: ORG,
                  chain_seq: 41,
                  problem: "anchor_mismatch",
                  detail: "the entry's hash is not the anchored one",
                },
              ],
              started_at: "2026-11-21T02:00:00.000Z",
              finished_at: "2026-11-21T02:00:06.000Z",
            },
          ],
        },
      },
    });
    renderAt("/admin/integrity");

    const chain = await screen.findByRole("listitem", { name: "Audit hash chains" });
    expect(within(chain).getByText("no findings")).toBeVisible();
    expect(within(chain).getByText("3 chains, 120 entries (4 anonymised)")).toBeVisible();

    const anchors = screen.getByRole("listitem", { name: "Audit anchors" });
    expect(within(anchors).getByText("findings")).toBeVisible();
    expect(
      within(anchors).getByText("Checked against the anchors of 2026-11-21, 2026-11-20"),
    ).toBeVisible();
    expect(within(anchors).getByText("Today's anchor already existed")).toBeVisible();
    expect(within(anchors).getByRole("columnheader", { name: "problem" })).toBeVisible();
    expect(within(anchors).getByText("anchor_mismatch")).toBeVisible();

    const passes = screen.getByRole("listitem", { name: "False-pass audit" });
    expect(within(passes).getByText("not run yet")).toBeVisible();
  });

  it("is closed to everyone but platform admins", async () => {
    stubApi({ "GET /api/v1/auth/me": { status: 200, body: me(false) } });
    renderAt("/admin/integrity");
    expect(await screen.findByText("Platform admins only")).toBeVisible();
  });
});

describe("Deleted organizations page", () => {
  it("lists what can be restored and restores it", async () => {
    let items = [
      {
        id: GONE,
        name: "Old Co",
        slug: "old-co",
        deleted_at: new Date(Date.now() - 2 * 86_400_000).toISOString(),
        restorable_until: new Date(Date.now() + 28 * 86_400_000).toISOString(),
      },
    ];
    const requests = stubApi({
      "GET /api/v1/auth/me": { status: 200, body: me(true) },
      "GET /api/v1/admin/orgs/deleted": () => ({ status: 200, body: { items } }),
      [`POST /api/v1/admin/orgs/${GONE}/restore`]: () => {
        items = [];
        return { status: 200, body: { id: GONE, name: "Old Co", slug: "old-co-2" } };
      },
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderAt("/admin/organizations");

    const row = (await screen.findByText("Old Co")).closest("tr");
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText("28 days")).toBeVisible();
    fireEvent.click(within(row as HTMLElement).getByRole("button", { name: /Restore/ }));
    expect(await screen.findByText(/Restored Old Co \(\/old-co-2\)/)).toBeVisible();
    await waitFor(() => {
      expect(screen.getByText("No deleted organizations")).toBeVisible();
    });
    expect(requests.some((r) => r.method === "POST" && r.path.endsWith("/restore"))).toBe(true);
  });
});
