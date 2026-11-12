import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Run } from "@/api/contract";
import { ExecutionControls } from "@/app/shell/ExecutionControls";
import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { readyPlan } from "@/features/execution/queries";
import { createExecutionStore, executionActions } from "@/features/execution/store";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-0000000000f1";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "POST /api/v1/projects/{project_id}/execute",
  "POST /api/v1/projects/{project_id}/plan",
  "POST /api/v1/projects/{project_id}/analyze",
];

function run(id: string, run_no: number, kind: Run["kind"], status: Run["status"]): Run {
  return {
    id,
    project_id: PROJECT,
    run_no,
    kind,
    status,
    phase: null,
    failure_reason: null,
    cancel_reason: null,
    trigger: "user",
    requested_by: null,
    plan_version: kind === "plan" ? 1 : 0,
    git_branch: null,
    parent_run_id: null,
    cancel_requested_at: null,
    pause_requested_at: null,
    pause_mode: null,
    summary: kind === "plan" ? { tasks: { total: 14 } } : {},
    started_at: null,
    completed_at: null,
    created_at: "2026-11-12T10:00:00.000Z",
    updated_at: "2026-11-12T10:00:00.000Z",
  };
}

const PLAN = run("r-plan", 2, "plan", "completed");

function renderControls(runs: Run[], ops: string[] = OPS) {
  const requests = stubApi({
    ...catalogRoute(ops),
    [`POST ${BASE}/execute`]: { status: 202, body: run("r3", 3, "build", "queued") },
    [`POST ${BASE}/plan`]: { status: 202, body: run("r3", 3, "plan", "queued") },
    [`POST ${BASE}/analyze`]: { status: 202, body: run("r3", 3, "analyze", "queued") },
  });
  const store = createExecutionStore(PROJECT);
  executionActions.hydrate(store, { run: runs[0] ?? null, tasks: [] });
  executionActions.setRuns(store, runs);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={store}>
        <ExecutionControls projectId={PROJECT} projectName="Shopfront" myRole="editor" />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
  return requests;
}

async function openDialog() {
  fireEvent.click(await screen.findByRole("button", { name: "Start Factory" }));
  return screen.findByRole("dialog", { name: "Start Factory" });
}

describe("start factory", () => {
  it("finds the newest completed plan that no build has used", () => {
    expect(readyPlan([PLAN, run("r1", 1, "build", "failed")])).toEqual({
      runId: "r-plan",
      runNo: 2,
      tasks: 14,
    });
    expect(readyPlan([run("r3", 3, "build", "completed"), PLAN])).toBeNull();
    expect(
      readyPlan([run("r3", 3, "plan", "failed"), run("r1", 1, "analyze", "completed")]),
    ).toBeNull();
  });

  it("can stop after planning", async () => {
    const requests = renderControls([]);
    const dialog = await openDialog();
    fireEvent.click(await within(dialog).findByRole("radio", { name: /Plan only/ }));
    fireEvent.change(within(dialog).getByLabelText(/Instructions for this run/), {
      target: { value: "Start with checkout." },
    });
    // A plan spends no build budget: no cap field.
    expect(within(dialog).queryByLabelText(/Spending cap/)).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: /Start planning/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/plan`)).toBe(true);
    });
    const post = requests.find((r) => r.path === `${BASE}/plan`);
    expect(post?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(JSON.parse(post?.body ?? "{}")).toEqual({
      prompt: "Start with checkout.",
      document_ids: null,
    });
  });

  it("builds from a finished plan with a spending cap", async () => {
    const requests = renderControls([PLAN]);
    const dialog = await openDialog();
    // The finished plan is preselected.
    expect(within(dialog).getByRole("radio", { name: /Build from plan #2/ })).toBeChecked();
    expect(within(dialog).getByText(/14 tasks/)).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(/Spending cap/), { target: { value: "25" } });
    fireEvent.click(within(dialog).getByRole("button", { name: /Start Factory/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/execute`)).toBe(true);
    });
    expect(
      JSON.parse(requests.find((r) => r.path === `${BASE}/execute`)?.body ?? "{}"),
    ).toMatchObject({
      plan_run_id: "r-plan",
      prompt: null,
      budget_usd: "25",
    });
  });

  it("offers only the starts the backend serves", async () => {
    renderControls([], ["POST /api/v1/projects/{project_id}/execute"]);
    const dialog = await openDialog();
    expect(await within(dialog).findByRole("radio", { name: /Build end to end/ })).toBeChecked();
    expect(within(dialog).queryByRole("radio", { name: /Plan only/ })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("radio", { name: /Analyze only/ })).not.toBeInTheDocument();
  });
});
