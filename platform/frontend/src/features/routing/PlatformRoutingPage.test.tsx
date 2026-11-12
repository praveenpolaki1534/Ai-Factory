import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PlatformRoutingPage } from "@/features/routing/PlatformRoutingPage";
import { SessionContext } from "@/features/session/org-context";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";
import { sessionValue } from "@/test/session-value";

const OPS = ["GET /api/v1/admin/routing-policy", "PUT /api/v1/admin/routing-policy"];

const RULES = {
  allowed_providers: ["anthropic", "openai"],
  zdr_required: false,
  local_only: false,
  max_effort: "max",
  disabled_models: ["legacy-model"],
  task_overrides: {},
  tier_models: {},
  downgradable_task_types: ["generate_tests"],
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
    generate_tests: {
      role: "testing",
      tier: "t1_light",
      effort: ["low", "medium", "high"],
      max_tokens: 16000,
    },
  },
};

const POLICY = {
  id: "pp1",
  version: 3,
  seeded: true,
  rules: RULES,
  updated_at: "2026-11-10T10:00:00.000Z",
  updated_by: null,
};

function renderPage(platformAdmin: boolean) {
  const session = sessionValue("owner");
  const value = {
    ...session,
    me: { ...session.me, user: { ...session.me.user, is_platform_admin: platformAdmin } },
  };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SessionContext.Provider value={value}>
        <PlatformRoutingPage />
      </SessionContext.Provider>
    </QueryClientProvider>,
  );
}

describe("platform routing policy", () => {
  it("saves the whole policy with the edited route, keeping fields it does not show", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      "GET /api/v1/admin/routing-policy": { status: 200, body: POLICY },
      "PUT /api/v1/admin/routing-policy": { status: 200, body: { ...POLICY, version: 4 } },
    });
    renderPage(true);
    const save = await screen.findByRole("button", { name: /Save for every organization/ });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Tier for Implement backend"), {
      target: { value: "t3_reasoning" },
    });
    fireEvent.change(screen.getByLabelText("Effort for Implement backend, attempt 1"), {
      target: { value: "high" },
    });
    fireEvent.click(screen.getByLabelText("Never downgrade: Implement backend"));
    fireEvent.click(save);
    await waitFor(() => {
      expect(requests.some((r) => r.method === "PUT")).toBe(true);
    });
    const body = JSON.parse(requests.find((r) => r.method === "PUT")?.body ?? "{}") as typeof RULES;
    expect(body.table.implement_backend).toEqual({
      role: "backend_dev",
      tier: "t3_reasoning",
      effort: ["high", "high", "high"],
      max_tokens: 32000,
    });
    expect(body.never_downgrade).toEqual(["implement_backend"]);
    expect(body.table.generate_tests).toEqual(RULES.table.generate_tests);
    expect(body.disabled_models).toEqual(["legacy-model"]);
  });

  it("refuses to save with no provider allowed", async () => {
    stubApi({
      ...catalogRoute(OPS),
      "GET /api/v1/admin/routing-policy": { status: 200, body: POLICY },
    });
    renderPage(true);
    fireEvent.click(await screen.findByLabelText("Anthropic"));
    fireEvent.click(screen.getByLabelText("Openai"));
    expect(screen.getByText("Allow at least one provider.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Save for every organization/ })).toBeDisabled();
  });

  it("asks nothing of the API for people who are not platform admins", async () => {
    const requests = stubApi({ ...catalogRoute(OPS) });
    renderPage(false);
    expect(await screen.findByText("Platform admins only")).toBeInTheDocument();
    expect(requests.some((r) => r.path === "/api/v1/admin/routing-policy")).toBe(false);
  });
});
