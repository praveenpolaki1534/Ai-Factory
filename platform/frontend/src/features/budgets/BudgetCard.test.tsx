import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { BudgetCard } from "@/features/budgets/BudgetCard";
import { problem, stubApi } from "@/test/api-stub";

const PROJECT = "01a1a7f7-0000-7000-8000-0000000000a1";
const PATH = `/api/v1/projects/${PROJECT}/budget`;

function budget(overrides: Record<string, unknown> = {}) {
  return {
    id: "b1",
    scope: "project",
    period: "lifetime",
    period_start: null,
    limit_usd: "25.000000",
    limit_tokens: null,
    policy: "pause_for_approval",
    warn_threshold_pct: 80,
    spent_usd: "21.500000",
    reserved_usd: "0.360000",
    remaining_usd: "3.140000",
    spent_tokens: 1200000,
    reserved_tokens: 52000,
    last_warned_pct: 80,
    exhausted_at: null,
    updated_at: "2026-11-05T10:00:00.000Z",
    ...overrides,
  };
}

function renderCard(canEdit: boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <BudgetCard projectId={PROJECT} canEdit={canEdit} />
    </QueryClientProvider>,
  );
}

describe("BudgetCard", () => {
  it("shows spend against the limit and lets a maintainer change it", async () => {
    let saved = false;
    const requests = stubApi({
      [`GET ${PATH}`]: () => ({
        status: 200,
        body: saved ? budget({ limit_usd: "40.000000", policy: "stop" }) : budget(),
      }),
      [`PUT ${PATH}`]: (request) => {
        const body = JSON.parse(request.body) as { limit_usd: string | null };
        if (body.limit_usd === "10") {
          return {
            status: 422,
            body: {
              ...problem(422, "validation_failed", "Request validation failed").body,
              errors: [
                {
                  loc: ["body", "limit_usd"],
                  msg: "The limit cannot be below what is already spent (21.500000)",
                  type: "below_spent",
                },
              ],
            },
          };
        }
        saved = true;
        return { status: 200, body: budget({ limit_usd: "40.000000", policy: "stop" }) };
      },
    });
    renderCard(true);

    expect(await screen.findByText("$21.50")).toBeInTheDocument();
    expect(
      screen.getByText(/spent of \$25\.00 · \$0\.36 reserved for calls in progress/),
    ).toBeVisible();
    expect(screen.getByRole("progressbar", { name: "Budget used" })).toHaveAttribute(
      "aria-valuenow",
      "86",
    );
    expect(screen.getByText("Pause and ask")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const form = within(screen.getByRole("form", { name: "Change the budget" }));
    fireEvent.change(form.getByLabelText("Limit (USD)"), { target: { value: "10" } });
    fireEvent.click(form.getByRole("button", { name: "Save budget" }));
    expect(
      await form.findByText("The limit cannot be below what is already spent (21.500000)"),
    ).toBeInTheDocument();

    fireEvent.change(form.getByLabelText("Limit (USD)"), { target: { value: "40" } });
    fireEvent.change(form.getByLabelText("When the limit is reached"), {
      target: { value: "stop" },
    });
    fireEvent.click(form.getByRole("button", { name: "Save budget" }));
    expect(await screen.findByText(/spent of \$40\.00/)).toBeInTheDocument();
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
    const lastPut = requests.filter((r) => r.method === "PUT").at(-1);
    expect(JSON.parse(lastPut?.body ?? "{}")).toEqual({
      limit_usd: "40",
      policy: "stop",
      warn_threshold_pct: 80,
    });
  });

  it("is read-only for other roles and marks an exhausted budget", async () => {
    stubApi({
      [`GET ${PATH}`]: {
        status: 200,
        body: budget({ spent_usd: "25.000000", exhausted_at: "2026-11-05T11:00:00Z" }),
      },
    });
    renderCard(false);
    expect(await screen.findByText("Limit reached")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
  });
});
