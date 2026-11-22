import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ApprovalCard } from "@/features/inbox/ApprovalCard";
import type { Approval } from "@/features/inbox/queries";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000007";

function approval(kind: string, title: string, details: Record<string, unknown>): Approval {
  return {
    id: `ap-${kind}`,
    run_id: "run-1",
    task_id: null,
    kind,
    status: "pending",
    title,
    details,
    payload_sha256: "a".repeat(64),
    required_role: "maintainer",
    decided_by: null,
    decided_at: null,
    decision_note: null,
    expires_at: "2026-11-24T10:00:00.000Z",
    created_at: "2026-11-23T10:00:00.000Z",
  } as Approval;
}

function renderCard(item: Approval) {
  stubApi({ ...catalogRoute([]) });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ApprovalCard projectId={PROJECT} approval={item} myRole="viewer" />
    </QueryClientProvider>,
  );
  return screen.getByRole("article", { name: item.title });
}

describe("approval details by kind", () => {
  it("shows a destructive database change with its migration and what it removes", () => {
    const card = renderCard(
      approval("destructive_db_change", "A migration drops data", {
        migration_file: "backend/migrations/versions/0007_drop_legacy.py",
        changes: [
          { table: "legacy_orders", operation: "drop_table" },
          { table: "customers", column: "fax", operation: "drop_column" },
          { operation: "truncate" },
          "not a change",
        ],
        validated_version: 3,
      }),
    );
    expect(within(card).getByText("Destructive database change")).toBeInTheDocument();
    expect(
      within(card).getByText("backend/migrations/versions/0007_drop_legacy.py"),
    ).toBeInTheDocument();
    const rows = within(
      within(card).getByRole("list", { name: "Destructive changes" }),
    ).getAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      "Drop tablelegacy_orders",
      "Drop columncustomers.fax",
      "Truncateunnamed table",
    ]);
    // The other plain fields are still listed; the file is not repeated.
    expect(within(card).getByText("Validated version")).toBeInTheDocument();
    expect(within(card).queryByText("Migration file")).not.toBeInTheDocument();
  });

  it("shows a destructive change that names nothing without inventing it", () => {
    const card = renderCard(approval("destructive_db_change", "A migration drops data", {}));
    expect(
      within(card).getByText("The request does not list what the migration removes."),
    ).toBeInTheDocument();
  });

  it("shows major dependency upgrades with both versions", () => {
    const card = renderCard(
      approval("dependency_major_upgrade", "Major upgrades", {
        upgrades: [
          { ecosystem: "npm", name: "react", from: "18.3.1", to: "19.0.0" },
          { ecosystem: "pypi", name: "pydantic", from: 1, to: 2 },
          { name: "leftpad" },
        ],
      }),
    );
    expect(within(card).getByText("Major dependency upgrade")).toBeInTheDocument();
    const rows = within(within(card).getByRole("list", { name: "Major upgrades" })).getAllByRole(
      "listitem",
    );
    expect(rows.map((r) => r.textContent)).toEqual([
      "react18.3.1 → 19.0.0npm",
      "pydantic1 → 2pypi",
      "leftpad? → ?",
    ]);
  });

  it("says so when an upgrade request lists no packages", () => {
    const card = renderCard(
      approval("dependency_major_upgrade", "Major upgrades", { upgrades: 3 }),
    );
    expect(within(card).getByText("The request does not list the packages.")).toBeInTheDocument();
  });

  it("lists the plan review's detail in the plan approval", () => {
    const card = renderCard(
      approval("plan", "Approve the plan of run 1", {
        plan_version: 1,
        run_kind: "build",
        tasks: [{ key: "backend.api", role: "backend_dev", title: "Orders API" }],
        notes: [],
        plan_review: {
          features_without_tests: ["Refunds"],
          tasks_without_gates: [],
          longest_chain: 5,
          failure_modes: [
            { feature: "Checkout", mode: "payment provider times out", handled: false },
            { feature: "Checkout", mode: "cart is empty", handled: true },
          ],
        },
      }),
    );
    const review = within(card).getByRole("group", { name: "Plan review" });
    expect(review).toHaveTextContent(
      "Plan review: 1 feature without a test · 0 tasks without gates · longest chain 5 tasks · 2 failure modes, 1 not handled",
    );
    expect(within(review).getByText("Refunds")).toBeInTheDocument();
    expect(within(review).getByText("Checkout: payment provider times out")).toBeInTheDocument();
    expect(within(review).getByText("1 other failure mode")).toBeInTheDocument();
    expect(within(review).queryByText("Tasks without a gate")).not.toBeInTheDocument();
  });

  it("shows no plan review for a plan that carries none", () => {
    const card = renderCard(
      approval("plan", "Approve the plan of run 1", { plan_version: 1, tasks: [], notes: [] }),
    );
    expect(within(card).queryByRole("group", { name: "Plan review" })).not.toBeInTheDocument();
  });
});
