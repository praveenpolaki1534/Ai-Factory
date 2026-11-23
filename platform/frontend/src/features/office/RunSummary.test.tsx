import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Run } from "@/api/contract";
import { createExecutionStore, ExecutionContext } from "@/features/execution/store";
import { RunSummary } from "@/features/office/RunSummary";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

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

const REPORT = {
  id: "ta_9",
  run_id: "r1",
  type: "change_report",
  name: "change-report-run-3.json",
  media_type: "application/json",
  size_bytes: 2048,
  metadata: { files_changed: 7, lines_added: 312, lines_removed: 145, kind: "final" },
  created_at: "2026-11-18T10:00:00Z",
};

describe("change report", () => {
  it("offers a finished modernize run's report and fetches its Markdown when opened", async () => {
    const requests = stubApi({
      ...catalogRoute([
        "GET /api/v1/projects/{project_id}/reports",
        "GET /api/v1/projects/{project_id}/reports/{report_id}",
      ]),
      "GET /api/v1/projects/p1/reports": { status: 200, body: { items: [REPORT] } },
      "GET /api/v1/projects/p1/reports/ta_9": {
        status: 200,
        body: {
          ...REPORT,
          content: { body: {}, markdown: "# Change report: run #3 (modernize)\n\n## Files\n" },
        },
      },
    });
    const store = createExecutionStore("p1");
    store.setState({ run: { ...RUN, kind: "modernize", status: "completed" } });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ExecutionContext.Provider value={store}>
          <RunSummary />
        </ExecutionContext.Provider>
      </QueryClientProvider>,
    );
    const region = await screen.findByRole("region", { name: "Change report" });
    expect(within(region).getByText(/7 files changed, \+312 -145 lines/)).toBeInTheDocument();
    const list = requests.find((r) => r.path === "/api/v1/projects/p1/reports");
    expect(new URLSearchParams(list?.search).get("type")).toBe("change_report");
    // The Markdown is fetched only when the person opens the report.
    expect(requests.some((r) => r.path.endsWith("/reports/ta_9"))).toBe(false);
    fireEvent.click(within(region).getByRole("button", { name: /Show report/ }));
    expect(
      await within(region).findByRole("heading", { name: "Change report: run #3 (modernize)" }),
    ).toBeInTheDocument();
    expect(within(region).getByRole("button", { name: /Download Markdown/ })).toBeInTheDocument();
  });

  it("is not offered while the run goes on, nor for a build", () => {
    renderWith({ ...RUN, kind: "modernize", status: "running" });
    expect(screen.queryByRole("region", { name: "Change report" })).toBeNull();
  });
});

describe("run summary story proof", () => {
  it("says how many stories were verified in a browser and names the ones that were not", () => {
    renderWith({
      ...RUN,
      status: "completed",
      summary: {
        checkpoints: {
          "sprint-1": { status: "passed", stories: { verified: ["REQ-0001"], failing: [] } },
          final: {
            status: "passed",
            stories: { verified: ["REQ-0001", "REQ-0002"], failing: ["REQ-0003"] },
          },
        },
      },
    });
    const line = screen.getByLabelText("Stories verified in a browser");
    expect(line).toHaveTextContent("2 of 3 stories verified in a browser · not verified: REQ-0003");
  });

  it("says why when no story test ran, and nothing when the run has no story tests", () => {
    renderWith({
      ...RUN,
      summary: {
        checkpoints: {
          final: { stories: { verified: [], failing: [], not_run: "no browser image" } },
        },
      },
    });
    expect(screen.getByLabelText("Stories verified in a browser")).toHaveTextContent(
      "No story was verified in a browser: no browser image",
    );
  });

  it("shows no line for a run without story tests", () => {
    renderWith({ ...RUN, summary: { checkpoints: { final: { status: "passed" } } } });
    expect(screen.queryByLabelText("Stories verified in a browser")).toBeNull();
  });
});

describe("run summary plan review", () => {
  it("shows the plan review as counts next to the story proof", () => {
    renderWith({
      ...RUN,
      summary: {
        plan_review: {
          features_without_tests: ["Refunds", "Checkout"],
          tasks_without_gates: [],
          longest_chain: 6,
          failure_modes: [{ feature: "Checkout", mode: "provider times out", handled: false }],
        },
      },
    });
    const line = screen.getByLabelText("Plan review");
    expect(line).toHaveTextContent(
      "Plan review: 2 features without tests · 0 tasks without gates · longest chain 6 tasks · 1 failure mode, 1 not handled",
    );
    // Counts only: the detail is in the plan approval.
    expect(line).not.toHaveTextContent("Refunds");
  });

  it("shows nothing for a run without a plan review, or one that is not a review", () => {
    renderWith(RUN);
    expect(screen.queryByLabelText("Plan review")).toBeNull();
    cleanup();
    renderWith({ ...RUN, summary: { plan_review: "pending" } });
    expect(screen.queryByLabelText("Plan review")).toBeNull();
  });
});
