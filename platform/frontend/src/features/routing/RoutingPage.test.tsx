import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RoutingPage } from "@/features/routing/RoutingPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";
import { WithSession } from "@/test/session";
import { TEST_ORG } from "@/test/session-value";

const BASE = `/api/v1/orgs/${TEST_ORG}`;
const OPS = [
  "GET /api/v1/orgs/{org_id}/routing-policy",
  "PUT /api/v1/orgs/{org_id}/routing-policy",
  "GET /api/v1/orgs/{org_id}/routing-policy/versions",
  "POST /api/v1/orgs/{org_id}/routing-policy/simulate",
];

const EFFECTIVE = {
  allowed_providers: ["anthropic"],
  zdr_required: false,
  local_only: false,
  max_effort: "max",
  disabled_models: [],
  task_overrides: {},
  tier_models: {},
  downgradable_task_types: [],
  never_downgrade: [],
  batch_eligible: [],
  fallback: { tier: "t2_balanced", effort: "medium", max_tokens: 8000 },
  table: {
    implement_backend: {
      role: "backend_dev",
      tier: "t2_balanced",
      effort: ["medium", "high", "high"],
      max_tokens: 32000,
    },
    design_architecture: {
      role: "architect",
      tier: "t3_reasoning",
      effort: ["high", "xhigh", "xhigh"],
      max_tokens: 32000,
    },
  },
};

const POLICY = {
  scope: "organization",
  id: "rp1",
  version: 4,
  platform_version: 2,
  rules: { disabled_models: [], task_overrides: {}, tier_models: {} },
  effective: EFFECTIVE,
  updated_at: "2026-11-10T10:00:00.000Z",
  updated_by: null,
};

function renderPage(role: "owner" | "member") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <WithSession role={role}>
        <RoutingPage />
      </WithSession>
    </QueryClientProvider>,
  );
}

function routes(extra: Record<string, unknown> = {}) {
  return {
    ...catalogRoute(OPS),
    [`GET ${BASE}/routing-policy`]: { status: 200, body: POLICY },
    [`GET ${BASE}/routing-policy/versions`]: {
      status: 200,
      body: { items: [], next_cursor: null },
    },
    [`GET ${BASE}/models`]: { status: 200, body: { items: [], next_cursor: null } },
    ...extra,
  } as Parameters<typeof stubApi>[0];
}

describe("model routing", () => {
  it("saves a task override with the version it was read at", async () => {
    const requests = stubApi(
      routes({ [`PUT ${BASE}/routing-policy`]: { status: 200, body: { ...POLICY, version: 5 } } }),
    );
    renderPage("owner");
    const tier = await screen.findByLabelText("Tier for Implement backend");
    fireEvent.change(tier, { target: { value: "t3_reasoning" } });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PUT")).toBe(true);
    });
    const put = requests.find((r) => r.method === "PUT");
    expect(put?.headers.get("if-match")).toBe('"rp-v4"');
    const body = JSON.parse(put?.body ?? "{}") as { rules: Record<string, unknown> };
    // Empty overrides are dropped; only the changed task is sent.
    expect(body.rules.task_overrides).toEqual({
      implement_backend: { tier: "t3_reasoning", effort: null, pinned: false },
    });
  });

  it("shows the router's choice and why other models do not qualify", async () => {
    stubApi(
      routes({
        [`POST ${BASE}/routing-policy/simulate`]: {
          status: 200,
          body: {
            selected: {
              model_config_id: "m1",
              model_id: "claude-sonnet-5-5",
              tier: "t2_balanced",
              effort: "medium",
              max_tokens: 32000,
              estimated_cost_usd: "0.120000",
              routing_reason: "Table default for implement backend",
              reason_codes: [],
              fallback_chain: ["claude-opus-5-5"],
            },
            error: null,
            candidates: [
              {
                model_config_id: "m2",
                model_id: "tiny-model",
                tier: "t1_light",
                eligible: false,
                reasons: ["context_too_large"],
                effort: null,
                estimated_cost_usd: "0.010000",
              },
            ],
          },
        },
      }),
    );
    renderPage("owner");
    const section = await screen.findByRole("region", { name: "Try the router" });
    fireEvent.click(within(section).getByRole("button", { name: /Simulate/ }));
    expect(
      await within(section).findByText(/claude-sonnet-5-5 at Balanced tier, medium effort/),
    ).toBeInTheDocument();
    expect(within(section).getByText("Context too large")).toBeInTheDocument();
  });

  it("is read-only for members", async () => {
    stubApi(routes());
    renderPage("member");
    expect(await screen.findByLabelText("Tier for Implement backend")).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Save changes/ })).not.toBeInTheDocument();
  });
});
