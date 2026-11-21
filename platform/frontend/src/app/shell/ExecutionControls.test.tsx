import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Run } from "@/api/contract";
import { ExecutionControls } from "@/app/shell/ExecutionControls";
import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { readyPlan, unfinishedRun } from "@/features/execution/queries";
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

function renderControls(
  runs: Run[],
  ops: string[] = OPS,
  projectStatus = "created",
  documents: string[] = [],
  extra: Parameters<typeof stubApi>[0] = {},
) {
  const requests = stubApi({
    ...catalogRoute(ops),
    [`GET ${BASE}/documents`]: {
      status: 200,
      body: { items: documents.map((id) => ({ id })), next_cursor: null },
    },
    [`GET ${BASE}`]: {
      status: 200,
      body: { id: PROJECT, name: "Shopfront", status: projectStatus },
    },
    [`POST ${BASE}/features`]: { status: 202, body: run("r3", 3, "feature", "queued") },
    [`POST ${BASE}/execute`]: { status: 202, body: run("r3", 3, "build", "queued") },
    [`POST ${BASE}/plan`]: { status: 202, body: run("r3", 3, "plan", "queued") },
    [`POST ${BASE}/analyze`]: { status: 202, body: run("r3", 3, "analyze", "queued") },
    ...extra,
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
      estimate: null, // planned before estimates
    });
    expect(readyPlan([run("r3", 3, "build", "completed"), PLAN])).toBeNull();
    expect(
      readyPlan([run("r3", 3, "plan", "failed"), run("r1", 1, "analyze", "completed")]),
    ).toBeNull();
  });

  it("offers to continue a run that stopped half-way instead of starting over", async () => {
    const half: Run = {
      ...run("r-half", 3, "build", "failed"),
      plan_version: 1,
      failure_reason: "wall_clock_exceeded",
      summary: { tasks: { total: 35, by_status: { completed: 10 } } },
    };
    const empty = run("r-empty", 4, "build", "cancelled"); // stopped before it had a plan
    expect(unfinishedRun([empty, half])).toEqual({
      runId: "r-half",
      runNo: 3,
      done: 10,
      total: 35,
    });
    expect(unfinishedRun([run("r5", 5, "build", "completed"), half])).toBeNull();
    expect(unfinishedRun([empty])).toBeNull();
    // A modernize run carries on the same way; an analysis has no tasks to carry on.
    const modernized: Run = { ...run("r-mod", 6, "modernize", "cancelled"), plan_version: 1 };
    expect(unfinishedRun([modernized])?.runNo).toBe(6);
    expect(unfinishedRun([{ ...run("r-an", 7, "analyze", "failed"), plan_version: 1 }])).toBeNull();

    const requests = renderControls(
      [empty, half],
      [...OPS, "POST /api/v1/projects/{project_id}/runs/{run_id}/resume"],
      "failed",
      [],
      {
        [`POST ${BASE}/runs/r-half/resume`]: { status: 202, body: { ...half, status: "running" } },
      },
    );
    const button = await screen.findByRole("button", { name: "Continue run #3" });
    expect(button).toHaveAttribute("title", expect.stringContaining("10 of 35 tasks are done"));
    expect(screen.getByRole("button", { name: /Start Factory/ })).toBeInTheDocument();
    fireEvent.click(button);
    await waitFor(() => {
      expect(
        requests.some((r) => r.method === "POST" && r.path.endsWith("/runs/r-half/resume")),
      ).toBe(true);
    });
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

  it("shows what a finished plan is expected to cost", async () => {
    renderControls([
      {
        ...PLAN,
        estimate: {
          p25_usd: "5.2",
          p50_usd: "7.10",
          p75_usd: "9.80",
          basis: "history",
          tasks: 14,
          samples: 120,
        },
      },
    ]);
    const dialog = await openDialog();
    expect(
      within(dialog).getByText(
        "Expected cost $5.20–$9.80, typically $7.10, from what 120 finished tasks cost.",
        { exact: false },
      ),
    ).toBeInTheDocument();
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

  it("starts a build without instructions from the project's documents", async () => {
    const requests = renderControls([run("r1", 1, "build", "failed")], OPS, "created", [
      "d1",
      "d2",
    ]);
    const dialog = await openDialog();
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/documents`)).toBe(true);
    });
    fireEvent.click(within(dialog).getByRole("button", { name: /Start Factory/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/execute`)).toBe(true);
    });
    expect(
      JSON.parse(requests.find((r) => r.path === `${BASE}/execute`)?.body ?? "{}"),
    ).toMatchObject({ plan_run_id: null, prompt: null, document_ids: ["d1", "d2"] });
  });

  it("offers only the starts the backend serves", async () => {
    renderControls([], ["POST /api/v1/projects/{project_id}/execute"]);
    const dialog = await openDialog();
    expect(await within(dialog).findByRole("radio", { name: /Build end to end/ })).toBeChecked();
    expect(within(dialog).queryByRole("radio", { name: /Plan only/ })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("radio", { name: /Analyze only/ })).not.toBeInTheDocument();
  });

  it("adds a feature to a completed project, with what must not change", async () => {
    const requests = renderControls(
      [run("r1", 1, "build", "completed")],
      [...OPS, "POST /api/v1/projects/{project_id}/features"],
      "completed",
    );
    const dialog = await openDialog();
    // On a built project, adding a feature is the preselected choice.
    const feature = await within(dialog).findByRole("radio", { name: /Add a feature/ });
    await waitFor(() => {
      expect(feature).toBeChecked();
    });
    const submit = within(dialog).getByRole("button", { name: /Add the feature/ });
    expect(submit).toBeDisabled(); // a feature needs a description
    fireEvent.change(within(dialog).getByLabelText("What should be added?"), {
      target: { value: "Let customers cancel an order." },
    });
    fireEvent.change(within(dialog).getByLabelText(/What must not change/), {
      target: { value: "Keep GET /orders as it is\n\n  Keep the database schema  " },
    });
    fireEvent.click(submit);
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/features`)).toBe(true);
    });
    const post = requests.find((r) => r.path === `${BASE}/features`);
    expect(post?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(JSON.parse(post?.body ?? "{}")).toEqual({
      description: "Let customers cancel an order.",
      document_ids: null,
      constraints: ["Keep GET /orders as it is", "Keep the database schema"],
      regression: { suites: ["unit"] },
    });
  });

  it("does not offer a feature on a project that is not built", async () => {
    renderControls([], [...OPS, "POST /api/v1/projects/{project_id}/features"]);
    const dialog = await openDialog();
    expect(await within(dialog).findByRole("radio", { name: /Build end to end/ })).toBeChecked();
    expect(within(dialog).queryByRole("radio", { name: /Add a feature/ })).not.toBeInTheDocument();
  });
});

const MODERNIZE_OPS = [
  ...OPS,
  "POST /api/v1/projects/{project_id}/modernize",
  "GET /api/v1/projects/{project_id}/sources",
];

describe("extend", () => {
  const EXTEND_OPS = [...MODERNIZE_OPS, "POST /api/v1/projects/{project_id}/features"];
  const extendProject = (sources: { id: string; status: string }[]) => ({
    [`GET ${BASE}`]: {
      status: 200,
      body: { id: PROJECT, name: "HRMS", status: "created", mode: "extend" },
    },
    [`GET ${BASE}/sources`]: { status: 200, body: { items: sources } },
  });

  it("adds features to the imported application, and offers nothing that would rebuild it", async () => {
    const requests = renderControls(
      [],
      EXTEND_OPS,
      "created",
      [],
      extendProject([{ id: "s1", status: "imported" }]),
    );
    const dialog = await openDialog();
    const feature = await within(dialog).findByRole("radio", { name: /Add a feature/ });
    await waitFor(() => {
      expect(feature).toBeChecked();
    });
    expect(within(dialog).getByText(/with your components and look/)).toBeInTheDocument();
    for (const name of [/Build end to end/, /Plan only/, /Modernize/]) {
      expect(within(dialog).queryByRole("radio", { name })).not.toBeInTheDocument();
    }
    fireEvent.change(within(dialog).getByLabelText("What should be added?"), {
      target: { value: "Add leave balances to the employee profile." },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: /Add the feature/ }));
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/features`)).toBe(true);
    });
    // No baseline flag: the server records one for every extend project's feature.
    expect(JSON.parse(requests.find((r) => r.path === `${BASE}/features`)?.body ?? "{}")).toEqual({
      description: "Add leave balances to the employee profile.",
      document_ids: null,
      constraints: [],
      regression: { suites: ["unit"] },
    });
  });

  it("waits for the import before a feature can be added", async () => {
    renderControls([], EXTEND_OPS, "created", [], extendProject([]));
    const dialog = await openDialog();
    expect(await within(dialog).findByRole("radio", { name: /Analyze only/ })).toBeChecked();
    expect(within(dialog).queryByRole("radio", { name: /Add a feature/ })).not.toBeInTheDocument();
    expect(
      within(dialog).queryByRole("radio", { name: /Build end to end/ }),
    ).not.toBeInTheDocument();
  });
});

describe("modernize", () => {
  it("improves imported code with the goals the person picks", async () => {
    const requests = renderControls([], MODERNIZE_OPS, "created", [], {
      [`GET ${BASE}/sources`]: { status: 200, body: { items: [{ id: "s1", status: "imported" }] } },
      [`POST ${BASE}/modernize`]: { status: 202, body: run("r1", 1, "modernize", "queued") },
    });
    const dialog = await openDialog();
    // Imported code that no run has built: modernizing it is the preselected choice.
    const modernize = await within(dialog).findByRole("radio", { name: /Modernize/ });
    await waitFor(() => {
      expect(modernize).toBeChecked();
    });
    const refactor = within(dialog).getByRole("checkbox", {
      name: "Code modernization and refactoring",
    });
    const testing = within(dialog).getByRole("checkbox", { name: "Improve testing" });
    expect(refactor).toBeChecked();
    expect(testing).toBeChecked();
    fireEvent.click(refactor);
    fireEvent.click(testing);
    const submit = within(dialog).getByRole("button", { name: /Start modernizing/ });
    expect(submit).toBeDisabled();
    expect(within(dialog).getByText("Pick at least one goal")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Generate documentation" }));
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Security improvements" }));
    fireEvent.change(within(dialog).getByLabelText("Notes for the agents (optional)"), {
      target: { value: "Keep every route as it is." },
    });
    expect(
      within(dialog).getByText(/runs the build, start and tests on the untouched code/),
    ).toBeInTheDocument();
    fireEvent.click(submit);
    await waitFor(() => {
      expect(requests.some((r) => r.path === `${BASE}/modernize`)).toBe(true);
    });
    const post = requests.find((r) => r.path === `${BASE}/modernize`);
    expect(post?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(JSON.parse(post?.body ?? "{}")).toEqual({
      operations: ["security_improvements", "generate_docs"], // in the list's order
      notes: "Keep every route as it is.",
      document_ids: null,
    });
  });

  it("is not offered for a project without code", async () => {
    renderControls([], MODERNIZE_OPS, "created", [], {
      [`GET ${BASE}/sources`]: { status: 200, body: { items: [] } },
    });
    const dialog = await openDialog();
    expect(await within(dialog).findByRole("radio", { name: /Build end to end/ })).toBeChecked();
    expect(within(dialog).queryByRole("radio", { name: /Modernize/ })).not.toBeInTheDocument();
  });
});

describe("a paused run", () => {
  it("says when the AI provider account has no usage left", () => {
    const paused: Run = {
      ...run("r6", 6, "feature", "paused"),
      paused_reason: "provider_quota",
      summary: {
        paused_limit: {
          reason: "provider_quota",
          message: "You have reached your specified API usage limits.",
        },
      },
    };
    renderControls([paused]);
    const note = screen.getByRole("status");
    expect(note).toHaveTextContent("AI provider usage limit reached");
    expect(note).toHaveAttribute(
      "title",
      expect.stringContaining(
        "The provider said: You have reached your specified API usage limits.",
      ),
    );
    expect(screen.getByRole("button", { name: "Resume" })).toHaveAttribute(
      "title",
      expect.stringContaining("Raise its spend limit or add credits"),
    );
  });

  it("shows nothing extra when a person paused it", () => {
    renderControls([{ ...run("r6", 6, "build", "paused"), paused_reason: "user" }]);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resume" })).toHaveAttribute(
      "title",
      "Resume the run",
    );
  });
});

describe("a running run", () => {
  it("says when a task waits for a person", () => {
    const waiting: Run = {
      ...run("r1", 1, "build", "running"),
      summary: {
        tasks: { total: 33, by_status: { pending: 32, waiting: 1 }, waiting_for_person: 1 },
      },
    };
    renderControls([waiting]);
    const note = screen.getByRole("status");
    expect(note).toHaveTextContent("Waiting for your answer");
    expect(note).toHaveAttribute("title", expect.stringContaining("in the Inbox"));
  });

  it("shows no note while its tasks are only working", () => {
    const busy: Run = {
      ...run("r1", 1, "build", "running"),
      // A review waiting for another task's fix is not waiting for a person.
      summary: { tasks: { total: 3, by_status: { running: 2, waiting: 1 } } },
    };
    renderControls([busy]);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
