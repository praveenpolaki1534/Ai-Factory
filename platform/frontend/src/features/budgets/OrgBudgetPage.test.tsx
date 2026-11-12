import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OrgBudgetPage } from "@/features/budgets/OrgBudgetPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";
import { WithSession } from "@/test/session";
import { TEST_ORG } from "@/test/session-value";

const BUDGET = {
  id: "b1",
  scope: "organization",
  period: "monthly",
  period_start: "2026-11-01T00:00:00.000Z",
  limit_usd: "100.000000",
  limit_tokens: null,
  policy: "pause_for_approval",
  warn_threshold_pct: 80,
  spent_usd: "85.000000",
  reserved_usd: "1.000000",
  remaining_usd: "14.000000",
  spent_tokens: 0,
  reserved_tokens: 0,
  last_warned_pct: 80,
  exhausted_at: null,
  updated_at: "2026-11-10T10:00:00.000Z",
};

function renderPage(role: "owner" | "admin") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <WithSession role={role}>
        <OrgBudgetPage />
      </WithSession>
    </QueryClientProvider>,
  );
}

describe("organization budget", () => {
  it("shows the spend against the limit and saves only what changed", async () => {
    const requests = stubApi({
      ...catalogRoute(["GET /api/v1/orgs/{org_id}/budget", "PUT /api/v1/orgs/{org_id}/budget"]),
      [`GET /api/v1/orgs/${TEST_ORG}/budget`]: { status: 200, body: BUDGET },
      [`PUT /api/v1/orgs/${TEST_ORG}/budget`]: {
        status: 200,
        body: { ...BUDGET, limit_usd: "150.000000" },
      },
    });
    renderPage("owner");
    expect(await screen.findByText("Over 80%")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Budget used" })).toHaveAttribute(
      "aria-valuenow",
      "85",
    );
    fireEvent.change(screen.getByLabelText("Limit in USD"), { target: { value: "150" } });
    fireEvent.click(screen.getByRole("button", { name: /Save budget/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PUT")).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.method === "PUT")?.body ?? "{}")).toEqual({
      limit_usd: "150",
    });
  });

  it("lets only owners change it", async () => {
    stubApi({
      ...catalogRoute(["GET /api/v1/orgs/{org_id}/budget"]),
      [`GET /api/v1/orgs/${TEST_ORG}/budget`]: { status: 200, body: BUDGET },
    });
    renderPage("admin");
    expect(await screen.findByText(/Only organization owners can change it/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Limit in USD")).not.toBeInTheDocument();
  });
});
