import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { ChangeChat } from "@/features/preview/ChangeChat";
import { type Change, EARLIER } from "@/features/preview/changes";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "GET /api/v1/projects/{project_id}/changes",
  "POST /api/v1/projects/{project_id}/features",
  "POST /api/v1/projects/{project_id}/approvals/{approval_id}/approve",
  "POST /api/v1/projects/{project_id}/approvals/{approval_id}/reject",
];
const SHA = "a".repeat(64);

function change(runNo: number, extra: Partial<Change>): Change {
  return {
    run_id: `run-${String(runNo)}`,
    run_no: runNo,
    request: "Add a CSV export to the courses table",
    status: "completed",
    phase: null,
    failure_reason: null,
    created_at: "2026-11-18T09:00:00.000Z",
    completed_at: "2026-11-18T09:20:00.000Z",
    tasks_total: 2,
    tasks_done: 2,
    tasks_failed: 0,
    spent_usd: "1.240000",
    summaries: ["Courses can be exported as CSV from the table's menu."],
    changed_files: ["frontend/src/features/courses/CoursesPage.tsx"],
    approval_id: null,
    approval_payload_sha256: null,
    questions_open: 0,
    ...extra,
  };
}

const DONE = change(12, {});
const WAITING = change(13, {
  run_id: "run-13",
  request: `Make the export include the teacher's name${EARLIER}\n- #12: Add a CSV export to the courses table`,
  status: "waiting_approval",
  completed_at: null,
  tasks_total: 3,
  tasks_done: 0,
  summaries: [],
  changed_files: [],
  approval_id: "appr-1",
  approval_payload_sha256: SHA,
});

function renderChat(canEdit = true, onShowNewVersion = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [
      {
        path: "/projects/:projectId/preview",
        element: (
          <ChangeChat
            projectId={PROJECT}
            canEdit={canEdit}
            onShowNewVersion={onShowNewVersion}
            showingNewVersion={false}
          />
        ),
      },
    ],
    { initialEntries: [`/projects/${PROJECT}/preview`] },
  );
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={createExecutionStore(PROJECT)}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
  return onShowNewVersion;
}

describe("change chat", () => {
  it("starts a change from an example and shows it in the conversation", async () => {
    let asked = false;
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/changes`]: () => ({
        status: 200,
        body: {
          items: asked
            ? [
                change(1, {
                  request: "Rename the Reports menu to Insights",
                  status: "queued",
                  tasks_total: 0,
                  tasks_done: 0,
                  summaries: [],
                  changed_files: [],
                }),
              ]
            : [],
        },
      }),
      [`POST ${BASE}/features`]: () => {
        asked = true;
        return { status: 202, body: { id: "run-1", run_no: 1, kind: "feature", status: "queued" } };
      },
    });
    renderChat();

    expect(await screen.findByText("What should change?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Rename the Reports menu to Insights" }));
    const draft = screen.getByRole("textbox", { name: "Describe a change" });
    expect(draft).toHaveValue("Rename the Reports menu to Insights");
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    const post = () => requests.find((r) => r.method === "POST" && r.path === `${BASE}/features`);
    await waitFor(() => {
      expect(post()).toBeDefined();
    });
    expect(JSON.parse(post()?.body ?? "{}")).toMatchObject({
      description: "Rename the Reports menu to Insights", // nothing built earlier: no context
      regression: { suites: ["unit"] },
    });
    expect(
      await screen.findByText("Planning the change: reading the code it touches…"),
    ).toBeInTheDocument();
    expect(draft).toHaveValue("");
  });

  it("shows what a change did and approves the next one's plan from the conversation", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/changes`]: { status: 200, body: { items: [DONE, WAITING] } },
      [`POST ${BASE}/approvals/appr-1/approve`]: { status: 200, body: {} },
    });
    renderChat();

    expect(
      await screen.findByText(/Done: 2 tasks, 1 file changed, the tests passed\. Spent \$1\.24/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Courses can be exported as CSV from the table's menu."),
    ).toBeInTheDocument();
    // The person's own words, without the context the platform added for the planner.
    expect(screen.getByText("Make the export include the teacher's name")).toBeInTheDocument();
    expect(screen.queryByText(/Earlier changes in this conversation/)).not.toBeInTheDocument();
    expect(screen.getByText(/The plan is ready: 3 tasks/)).toBeInTheDocument();
    // Only the latest change offers the new version, and only when it is done.
    expect(screen.queryByRole("button", { name: "Show the new version" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Approve plan" }));
    const approve = () =>
      requests.find((r) => r.method === "POST" && r.path === `${BASE}/approvals/appr-1/approve`);
    await waitFor(() => {
      expect(approve()).toBeDefined();
    });
    expect(JSON.parse(approve()?.body ?? "{}")).toEqual({ payload_sha256: SHA });
  });

  it("gives a follow-up the earlier changes as context and restarts the preview on request", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/changes`]: { status: 200, body: { items: [DONE] } },
      [`POST ${BASE}/features`]: {
        status: 202,
        body: { id: "run-14", run_no: 14, kind: "feature", status: "queued" },
      },
    });
    const onShowNewVersion = renderChat();

    fireEvent.click(await screen.findByRole("button", { name: "Show the new version" }));
    expect(onShowNewVersion).toHaveBeenCalledTimes(1);

    const draft = screen.getByRole("textbox", { name: "Describe a change" });
    fireEvent.change(draft, { target: { value: "Also add the date" } });
    fireEvent.keyDown(draft, { key: "Enter", ctrlKey: true });
    const post = () => requests.find((r) => r.method === "POST" && r.path === `${BASE}/features`);
    await waitFor(() => {
      expect(post()).toBeDefined();
    });
    const body = JSON.parse(post()?.body ?? "{}") as { description: string };
    expect(body.description).toBe(
      `Also add the date${EARLIER}\n- #12: Add a CSV export to the courses table`,
    );
  });

  it("lets a viewer read the conversation without asking for changes", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/changes`]: { status: 200, body: { items: [WAITING] } },
    });
    renderChat(false);

    expect(await screen.findByText(/The plan is ready/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve plan" })).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Describe a change" })).toBeDisabled();
    expect(
      screen.getByText("Only project editors and maintainers can ask for changes."),
    ).toBeInTheDocument();
  });
});
