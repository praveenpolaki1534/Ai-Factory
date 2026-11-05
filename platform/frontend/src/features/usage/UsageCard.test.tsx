import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { UsageCard } from "@/features/usage/UsageCard";
import { problem, stubApi } from "@/test/api-stub";

const PROJECT = "01a1a7f7-0000-7000-8000-0000000000a1";
const PATH = `/api/v1/projects/${PROJECT}/cost`;

function trend(lastCost: string) {
  // 30 UTC days ending 2026-11-05.
  return Array.from({ length: 30 }, (_, i) => ({
    day: new Date(Date.UTC(2026, 9, 7 + i)).toISOString().slice(0, 10),
    cost_usd: i === 29 ? lastCost : "0.000000",
  }));
}

function cost(overrides: Record<string, unknown> = {}) {
  return {
    spent_usd: "0.420000",
    reserved_usd: "0.000000",
    budget: {
      limit_usd: "25.000000",
      remaining_usd: "24.580000",
      policy: "pause_for_approval",
      warn_threshold_pct: 80,
      last_warned_pct: null,
    },
    estimate: null,
    tokens: { input: 3000, output: 1500, cache_read: 1000000, cache_write: 100000 },
    cache: { hit_ratio: 0.9066, estimated_savings_usd: "0.087500" },
    failed_requests: { calls: 1, cost_usd: "0.020000" },
    by_agent_role: [
      { agent_role: "backend_dev", cost_usd: "0.300000", tokens: 1500 },
      { agent_role: "orchestrator", cost_usd: "0.120000", tokens: 1103000 },
    ],
    by_model: [
      {
        model: "claude-haiku-5-5",
        model_config_id: "m1",
        tier: "t1_light",
        cost_usd: "0.420000",
        tokens: 1104500,
      },
    ],
    per_unit: null,
    trend: trend("0.320000"),
    ...overrides,
  };
}

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <UsageCard projectId={PROJECT} />
    </QueryClientProvider>,
  );
}

describe("UsageCard", () => {
  it("shows tokens, cache savings, failed calls and the breakdowns from the ledger", async () => {
    stubApi({ [`GET ${PATH}`]: { status: 200, body: cost() } });
    renderCard();
    expect(await screen.findByText("91%")).toBeInTheDocument();
    expect(screen.getByText("saved about $0.0875")).toBeInTheDocument();
    expect(screen.getByText("cost $0.02")).toBeInTheDocument();
    const models = screen.getByRole("region", { name: "By model" });
    expect(within(models).getByText("claude-haiku-5-5")).toBeInTheDocument();
    expect(within(models).getByText("$0.42")).toBeInTheDocument();
    const roles = screen.getByRole("region", { name: "By agent role" });
    expect(within(roles).getByText("Backend developer")).toBeInTheDocument();
    expect(within(roles).getByText("$0.30")).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: /highest on 2026-11-05 \(\$0\.32\)/ }),
    ).toBeInTheDocument();
  });

  it("explains that nothing has been spent yet", async () => {
    stubApi({
      [`GET ${PATH}`]: {
        status: 200,
        body: cost({
          tokens: { input: 0, output: 0, cache_read: 0, cache_write: 0 },
          failed_requests: { calls: 0, cost_usd: "0.000000" },
          by_model: [],
          by_agent_role: [],
          trend: trend("0.000000"),
        }),
      },
    });
    renderCard();
    expect(await screen.findByText(/No AI calls yet/)).toBeInTheDocument();
  });

  it("shows API problems with a retry", async () => {
    stubApi({ [`GET ${PATH}`]: problem(404, "not_found", "Not found") });
    renderCard();
    expect(await screen.findByRole("button", { name: /try again|retry/i })).toBeInTheDocument();
  });
});
