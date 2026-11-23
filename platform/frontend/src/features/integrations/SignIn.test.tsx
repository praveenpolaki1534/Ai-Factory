import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { IntegrationsPage } from "@/features/integrations/IntegrationsPage";
import { goTo } from "@/features/integrations/queries";
import { TrelloReturnPage } from "@/features/integrations/TrelloReturnPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";
import { WithSession } from "@/test/session";
import { TEST_ORG } from "@/test/session-value";

vi.mock("@/features/integrations/queries", async (original) => ({
  ...(await original<typeof import("@/features/integrations/queries")>()),
  goTo: vi.fn(),
}));

const OPS = [
  "GET /api/v1/orgs/{org_id}/integrations",
  "POST /api/v1/orgs/{org_id}/integrations",
  "GET /api/v1/integrations/sign-in",
  "POST /api/v1/orgs/{org_id}/integrations/oauth",
  "GET /api/v1/orgs/{org_id}/integrations/oauth/{state_id}",
  "POST /api/v1/orgs/{org_id}/integrations/github-app",
];
const BASE = `/api/v1/orgs/${TEST_ORG}/integrations`;
const TRELLO_URL = "https://trello.com/1/authorize?key=trello-key";
const OPTIONS = {
  items: [
    { provider: "jira", label: "Jira Cloud", kind: "oauth", base_url: "optional",
      authorize_url: null, api_key: null },
    { provider: "azure_devops", label: "Azure DevOps", kind: "oauth", base_url: "required",
      authorize_url: null, api_key: null },
    { provider: "trello", label: "Trello", kind: "trello", base_url: null,
      authorize_url: TRELLO_URL, api_key: "trello-key" },
  ],
}; // prettier-ignore
// Built at runtime so secret scanners do not flag a token-shaped literal.
const TRELLO_TOKEN = `ATTA${"b".repeat(60)}`;

function renderAt(path: string, routes: { path: string; page: ReactNode }[]) {
  const router = createMemoryRouter(
    [
      ...routes.map((r) => ({ path: r.path, element: <WithSession>{r.page}</WithSession> })),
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

const PAGE = [{ path: "/settings/integrations", page: <IntegrationsPage /> }];

beforeEach(() => {
  vi.mocked(goTo).mockClear();
});

describe("signing in at the tool", () => {
  it("sends the person to the tool's consent page", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}`]: { status: 200, body: { items: [] } },
      "GET /api/v1/integrations/sign-in": { status: 200, body: OPTIONS },
      [`POST ${BASE}/oauth`]: {
        status: 201,
        body: { id: "s1", authorize_url: "https://auth.atlassian.com/authorize?state=x" },
      },
    });
    renderAt("/settings/integrations", PAGE);
    const card = await screen.findByRole("list", { name: "Sign-in options" });
    expect(within(card).getByRole("button", { name: "Sign in with Azure DevOps" })).toBeDisabled();
    fireEvent.change(within(card).getByLabelText("Jira Cloud site (optional)"), {
      target: { value: "https://acme.atlassian.net" },
    });
    fireEvent.click(within(card).getByRole("button", { name: "Sign in with Jira Cloud" }));
    await waitFor(() => {
      expect(goTo).toHaveBeenCalledWith("https://auth.atlassian.com/authorize?state=x");
    });
    const started = requests.find((r) => r.method === "POST");
    expect(JSON.parse(started?.body ?? "{}")).toEqual({
      provider: "jira",
      base_url: "https://acme.atlassian.net",
    });
    fireEvent.click(within(card).getByRole("button", { name: "Sign in with Trello" }));
    expect(goTo).toHaveBeenLastCalledWith(TRELLO_URL);
  });

  it("installs the GitHub App from its installation page", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}`]: { status: 200, body: { items: [] } },
      "GET /api/v1/integrations/sign-in": {
        status: 200,
        body: {
          items: [
            {
              provider: "github_projects",
              label: "GitHub (the AI Factory app)",
              kind: "github_app",
              base_url: null,
              authorize_url: null,
              api_key: null,
            },
          ],
        },
      },
      [`POST ${BASE}/github-app`]: {
        status: 201,
        body: {
          id: "s9",
          authorize_url: "https://github.com/apps/ai-factory/installations/new?state=x",
        },
      },
    });
    renderAt("/settings/integrations", PAGE);
    const card = await screen.findByRole("list", { name: "Sign-in options" });
    fireEvent.click(
      within(card).getByRole("button", { name: "Install the AI Factory app on GitHub" }),
    );
    await waitFor(() => {
      expect(goTo).toHaveBeenCalledWith(
        "https://github.com/apps/ai-factory/installations/new?state=x",
      );
    });
    expect(requests.some((r) => r.method === "POST" && r.path.endsWith("/github-app"))).toBe(true);
  });

  it("offers nothing to sign in with when the platform has no app", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}`]: { status: 200, body: { items: [] } },
      "GET /api/v1/integrations/sign-in": { status: 200, body: { items: [] } },
    });
    renderAt("/settings/integrations", PAGE);
    expect(await screen.findByText("No connections yet")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Sign-in options" })).toBeNull();
    expect(screen.getByLabelText("Token")).toBeInTheDocument(); // tokens still work
  });

  it("follows a sign-in back from the tool until the worker has it", async () => {
    let polls = 0;
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}`]: { status: 200, body: { items: [] } },
      "GET /api/v1/integrations/sign-in": { status: 200, body: OPTIONS },
      [`GET ${BASE}/oauth/s1`]: () => {
        polls += 1;
        return {
          status: 200,
          body: {
            id: "s1",
            provider: "jira",
            status: polls < 2 ? "exchanging" : "connected",
            error: null,
            connection_id: polls < 2 ? null : "c1",
            created_at: "2026-11-21T10:00:00Z",
          },
        };
      },
    });
    renderAt("/settings/integrations?oauth=s1", PAGE);
    expect(await screen.findByText("Finishing the sign-in…")).toBeInTheDocument();
    expect(
      await screen.findByText(
        "Signed in to Jira Cloud. The connection is being checked.",
        {},
        { timeout: 4000 },
      ),
    ).toBeInTheDocument();
  });

  it("says why a return from the tool was refused", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}`]: { status: 200, body: { items: [] } },
      "GET /api/v1/integrations/sign-in": { status: 200, body: OPTIONS },
    });
    renderAt("/settings/integrations?oauth_error=invalid", PAGE);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "That sign-in link is not valid any more",
    );
  });
});

describe("Trello's return", () => {
  it("connects the token from the fragment and clears the address", async () => {
    window.history.replaceState(null, "", `/settings/integrations/trello#token=${TRELLO_TOKEN}`);
    const requests = stubApi({
      ...catalogRoute(OPS),
      "GET /api/v1/integrations/sign-in": { status: 200, body: OPTIONS },
      [`POST ${BASE}`]: { status: 201, body: {} },
    });
    const router = renderAt("/settings/integrations/trello", [
      { path: "/settings/integrations/trello", page: <TrelloReturnPage /> },
      { path: "/settings/integrations", page: <p>integrations</p> },
    ]);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/settings/integrations");
    });
    expect(window.location.hash).toBe("");
    const sent = requests.find((r) => r.method === "POST");
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({
      provider: "trello",
      name: null,
      base_url: null,
      username: "trello-key",
      token: TRELLO_TOKEN,
    });
  });

  it("says so when Trello sent no token", async () => {
    window.history.replaceState(null, "", "/settings/integrations/trello");
    stubApi({
      ...catalogRoute(OPS),
      "GET /api/v1/integrations/sign-in": { status: 200, body: OPTIONS },
    });
    renderAt("/settings/integrations/trello", [
      { path: "/settings/integrations/trello", page: <TrelloReturnPage /> },
    ]);
    expect(await screen.findByRole("alert")).toHaveTextContent("Trello did not send a token back");
  });
});
