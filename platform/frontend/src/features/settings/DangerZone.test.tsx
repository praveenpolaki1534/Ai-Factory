import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";

import { routes } from "@/app/routes";
import { stubApi } from "@/test/api-stub";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const OTHER = "01a1a7f7-3080-74e4-9f43-0337523400b2";

function me(organizations: { id: string; name: string; slug: string; role: string }[]) {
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
    organizations,
  };
}

function renderSettings() {
  const router = createMemoryRouter(routes, { initialEntries: ["/settings"] });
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

describe("Deleting the organization", () => {
  it("needs the owner to type its name, then deletes it and leaves for the dashboard", async () => {
    let deleted = false;
    const requests = stubApi({
      "GET /api/v1/auth/me": () => ({
        status: 200,
        body: me([
          ...(deleted ? [] : [{ id: ORG, name: "Ada Co", slug: "ada-co", role: "owner" }]),
          { id: OTHER, name: "Side Co", slug: "side-co", role: "member" },
        ]),
      }),
      [`DELETE /api/v1/orgs/${ORG}`]: () => {
        deleted = true;
        return {
          status: 202,
          body: {
            id: ORG,
            deleted_at: "2026-11-21T10:00:00.000Z",
            restorable_until: "2026-12-21T10:00:00.000Z",
            projects: 3,
            runs_cancelled: 1,
            previews_stopped: 0,
          },
        };
      },
    });
    const router = renderSettings();

    const zone = await screen.findByRole("region", { name: "Danger zone" });
    const button = within(zone).getByRole("button", { name: /Delete the organization/ });
    expect(button).toBeDisabled();
    fireEvent.change(within(zone).getByLabelText("Type Ada Co to confirm"), {
      target: { value: "ada co" },
    });
    expect(button).toBeDisabled(); // exactly the name
    fireEvent.change(within(zone).getByLabelText("Type Ada Co to confirm"), {
      target: { value: "Ada Co" },
    });
    fireEvent.click(button);

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/");
    });
    expect(requests.some((r) => r.method === "DELETE" && r.path === `/api/v1/orgs/${ORG}`)).toBe(
      true,
    );
    expect(await screen.findByText("Ada Co was deleted")).toBeInTheDocument();
  });

  it("is not offered to anyone but an owner", async () => {
    stubApi({
      "GET /api/v1/auth/me": {
        status: 200,
        body: me([{ id: ORG, name: "Ada Co", slug: "ada-co", role: "admin" }]),
      },
    });
    renderSettings();
    expect(await screen.findByRole("heading", { name: "Settings" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Danger zone" })).toBeNull();
  });
});
