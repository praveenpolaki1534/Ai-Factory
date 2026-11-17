import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Run } from "@/api/contract";
import { createExecutionStore, ExecutionContext } from "@/features/execution/store";
import { RunSummary } from "@/features/office/RunSummary";

const RUN: Run = {
  id: "r1",
  project_id: "p1",
  run_no: 3,
  kind: "build",
  status: "running",
  phase: "developing",
  failure_reason: null,
  cancel_reason: null,
  trigger: "user",
  requested_by: null,
  plan_version: 1,
  git_branch: null,
  parent_run_id: null,
  cancel_requested_at: null,
  pause_requested_at: null,
  pause_mode: null,
  summary: {},
  started_at: null,
  completed_at: null,
  created_at: "2026-11-17T10:00:00Z",
  updated_at: "2026-11-17T10:00:00Z",
};

function renderWith(run: Run) {
  const store = createExecutionStore("p1");
  store.setState({ run });
  render(
    <ExecutionContext.Provider value={store}>
      <RunSummary />
    </ExecutionContext.Provider>,
  );
}

describe("run summary cost", () => {
  it("shows what the run spent against what its plan was expected to cost", () => {
    renderWith({
      ...RUN,
      budget: { limit_usd: null, spent_usd: "3.456", inherits_from: "project" },
      estimate: {
        p25_usd: "5.20",
        p50_usd: "7.10",
        p75_usd: "9.80",
        basis: "defaults",
        tasks: 37,
        samples: 0,
      },
    });
    const cost = screen.getByText("Cost").nextElementSibling as HTMLElement;
    expect(cost).toHaveTextContent("$3.46expected $5.20–$9.80");
    expect(cost).toHaveAttribute(
      "title",
      "Expected $5.20–$9.80, typically $7.10, from default figures: too few finished tasks to learn from yet",
    );
  });

  it("shows where an active run is heading", () => {
    renderWith({
      ...RUN,
      budget: { limit_usd: null, spent_usd: "4.00", inherits_from: "project" },
      estimate: {
        p25_usd: "5.20",
        p50_usd: "7.10",
        p75_usd: "9.80",
        basis: "history",
        tasks: 37,
        samples: 80,
      },
      forecast: {
        p25_usd: "6.90",
        p50_usd: "7.60",
        p75_usd: "8.40",
        remaining_tasks: 12,
        basis: "plan",
      },
    });
    const cost = screen.getByText("Cost").nextElementSibling as HTMLElement;
    expect(cost).toHaveTextContent("$4.00heading for $6.90–$8.40");
    expect(cost.getAttribute("title")).toBe(
      "Heading for $6.90–$8.40: 12 tasks left, at the plan's expected cost per task. " +
        "Expected $5.20–$9.80, typically $7.10, from what 80 finished tasks cost",
    );
  });

  it("shows a dash for a run planned before estimates and without spend", () => {
    renderWith(RUN);
    const cost = screen.getByText("Cost").nextElementSibling as HTMLElement;
    expect(cost).toHaveTextContent("–");
    expect(cost).not.toHaveAttribute("title");
  });
});
