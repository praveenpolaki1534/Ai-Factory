import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";

import { routes } from "@/app/routes";
import { problem, stubApi } from "@/test/api-stub";

const ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";
const SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing";

function me(platformAdmin: boolean) {
  return {
    user: {
      id: "01a1a7f7-0000-7000-8000-000000000001",
      email: "ada@example.test",
      display_name: "Ada",
      is_platform_admin: platformAdmin,
      email_verified_at: "2026-11-05T10:00:00.000Z",
      default_organization_id: ORG,
      settings: {},
      created_at: "2026-11-05T10:00:00.000Z",
    },
    organizations: [{ id: ORG, name: "Ada Co", slug: "ada-co", role: "owner" }],
  };
}

function model(overrides: Record<string, unknown> = {}) {
  return {
    id: "m-opus",
    scope: "platform",
    provider: { id: "p1", kind: "anthropic", name: "Anthropic", scope: "platform" },
    model_id: "claude-opus-5-5",
    display_name: "Claude Opus 5.5",
    tier_eligibility: ["t3_reasoning"],
    max_input_tokens: 1000000,
    max_output_tokens: 128000,
    pricing_kind: "api",
    pricing_status: "unverified",
    prices: {
      input: "4.000000",
      output: "20.000000",
      cache_read: "0.200000",
      cache_write_5m: "5.000000",
      cache_write_1h: "8.000000",
    },
    price_derived: ["cache_write_5m", "cache_write_1h"],
    price_tiers: [],
    batch_discount: "0.500000",
    infra_cost_per_hour: null,
    infra_cost_per_mtok: null,
    pricing_source_url: SOURCE,
    pricing_verified_at: null,
    pricing_verified_by: null,
    capabilities: {},
    effort_levels_allowed: ["low", "medium", "high", "xhigh", "max"],
    requires_retention_days: null,
    availability_status: "available",
    priority: 10,
    enabled: true,
    created_at: "2026-11-05T10:00:00.000Z",
    updated_at: "2026-11-05T10:00:00.000Z",
    ...overrides,
  };
}

const ORG_MODEL = model({
  id: "m-org",
  scope: "organization",
  model_id: "llama-3-70b",
  display_name: "Llama 3 70B",
  provider: { id: "p2", kind: "openai_compatible", name: "Ollama", scope: "organization" },
  tier_eligibility: ["t1_light", "t2_balanced"],
  prices: {
    input: "0.125000",
    output: "0.500000",
    cache_read: null,
    cache_write_5m: null,
    cache_write_1h: null,
  },
  price_derived: [],
  enabled: false,
});

function renderModels() {
  const router = createMemoryRouter(routes, { initialEntries: ["/settings/models"] });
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

describe("Models page", () => {
  it("shows prices and status; platform rows are read-only for an org admin", async () => {
    const requests = stubApi({
      "GET /api/v1/auth/me": { status: 200, body: me(false) },
      [`GET /api/v1/orgs/${ORG}/models`]: {
        status: 200,
        body: { items: [model(), ORG_MODEL], next_cursor: null },
      },
      [`PATCH /api/v1/orgs/${ORG}/models/m-org`]: problem(
        409,
        "pricing_unverified",
        "Pricing unverified",
        "Verify this model's pricing before enabling it.",
      ),
    });
    renderModels();

    const opus = await screen.findByRole("row", { name: /Claude Opus 5\.5/ });
    expect(within(opus).getByText("$4.00")).toBeInTheDocument();
    expect(within(opus).getByText("$20.00")).toBeInTheDocument();
    expect(within(opus).getByText("$0.20")).toBeInTheDocument();
    expect(within(opus).getByText("Unverified")).toBeInTheDocument();
    expect(within(opus).getByText("On")).toBeInTheDocument();
    expect(within(opus).queryByRole("switch")).not.toBeInTheDocument();
    expect(within(opus).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("Platform models are managed by the platform operator.")).toBeVisible();

    const llama = screen.getByRole("row", { name: /Llama 3 70B/ });
    expect(within(llama).getByText("$0.125")).toBeInTheDocument();
    expect(within(llama).getByText("Light, Balanced")).toBeInTheDocument();
    const toggle = within(llama).getByRole("switch", { name: "Enable Llama 3 70B" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);
    expect(
      await screen.findByText("Verify this model's pricing before enabling it."),
    ).toBeInTheDocument();
    const patch = requests.find((r) => r.method === "PATCH");
    expect(JSON.parse(patch?.body ?? "{}")).toEqual({ enabled: true });
  });

  it("lets a platform admin verify platform prices through the admin route", async () => {
    let verified = false;
    const requests = stubApi({
      "GET /api/v1/auth/me": { status: 200, body: me(true) },
      [`GET /api/v1/orgs/${ORG}/models`]: () => ({
        status: 200,
        body: {
          items: [
            verified
              ? model({ pricing_status: "verified", pricing_verified_at: "2026-11-05T11:00:00Z" })
              : model(),
          ],
          next_cursor: null,
        },
      }),
      "POST /api/v1/admin/models/m-opus/verify-pricing": () => {
        verified = true;
        return { status: 200, body: model({ pricing_status: "verified" }) };
      },
    });
    renderModels();

    fireEvent.click(
      await screen.findByRole("button", { name: "Verify pricing of Claude Opus 5.5" }),
    );
    const form = within(screen.getByRole("form", { name: /Verify pricing: Claude Opus 5\.5/ }));
    expect(screen.getByText(/Cache write \(5 min\), Cache write \(1 hour\)/)).toBeInTheDocument();
    expect(form.getByLabelText("Pricing page URL")).toHaveValue(SOURCE);
    const submit = form.getByRole("button", { name: "Mark as verified" });
    expect(submit).toBeDisabled();
    fireEvent.change(form.getByLabelText("Cache write (5 min)"), { target: { value: "5.00" } });
    fireEvent.click(form.getByRole("checkbox"));
    fireEvent.click(submit);

    const row = await screen.findByRole("row", { name: /Claude Opus 5\.5/ });
    expect(await within(row).findByText("Verified")).toBeInTheDocument();
    const post = requests.find((r) => r.method === "POST");
    expect(JSON.parse(post?.body ?? "{}")).toEqual({
      source_url: SOURCE,
      confirm: true,
      prices: {
        input: "4.000000",
        output: "20.000000",
        cache_read: "0.200000",
        cache_write_5m: "5.00",
        cache_write_1h: "8.000000",
      },
    });
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });
});
