import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { SkipTaskSection, TaskDiffSection } from "@/features/tasks/TaskChanges";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;

function wrap(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

describe("task changes", () => {
  it("shows the landed diff file by file", async () => {
    stubApi({
      ...catalogRoute(["GET /api/v1/projects/{project_id}/tasks/{task_id}/diff"]),
      [`GET ${BASE}/tasks/t1/diff`]: {
        status: 200,
        body: {
          task_id: "t1",
          source: "landed_attempt",
          format: "structured",
          base_commit: "a1",
          attempt_commit: "b2",
          merged_commit: "c3",
          agent_execution_id: null,
          stats: { files_changed: 1, insertions: 2, deletions: 0 },
          files: [
            {
              path: "backend/app/orders.py",
              status: "added",
              old_path: null,
              additions: 2,
              deletions: 0,
              binary: false,
              hunks: [
                {
                  old_start: 0,
                  old_lines: 0,
                  new_start: 1,
                  new_lines: 2,
                  lines: [
                    { op: "+", text: "from fastapi import APIRouter" },
                    { op: "+", text: "router = APIRouter()" },
                  ],
                },
              ],
            },
          ],
          patch: null,
          truncated: false,
        },
      },
    });
    wrap(<TaskDiffSection projectId={PROJECT} taskId="t1" status="completed" />);
    const file = await screen.findByRole("button", { name: /backend\/app\/orders\.py/ });
    expect(screen.getByText("1 files, +2 −0")).toBeInTheDocument();
    fireEvent.click(file);
    expect(await screen.findByText("router = APIRouter()")).toBeInTheDocument();
  });

  it("skips a mandatory task only with a reason and an explicit force", async () => {
    const requests = stubApi({
      ...catalogRoute(["POST /api/v1/projects/{project_id}/tasks/{task_id}/skip"]),
      [`POST ${BASE}/tasks/t1/skip`]: { status: 200, body: { id: "t1", status: "skipped" } },
    });
    wrap(
      <SkipTaskSection
        projectId={PROJECT}
        taskId="t1"
        status="ready"
        mandatory
        myRole="maintainer"
      />,
    );
    fireEvent.click(await screen.findByText("Skip this task"));
    const submit = screen.getByRole("button", { name: /Skip task/ });
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Reason"), {
      target: { value: "Payments are out of scope" },
    });
    fireEvent.click(screen.getByLabelText("Skip even though it is mandatory"));
    fireEvent.click(submit);
    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST")).toBe(true);
    });
    expect(JSON.parse(requests.find((r) => r.method === "POST")?.body ?? "{}")).toEqual({
      reason: "Payments are out of scope",
      force: true,
    });
  });

  it("offers skip to maintainers only", () => {
    stubApi(catalogRoute(["POST /api/v1/projects/{project_id}/tasks/{task_id}/skip"]));
    wrap(
      <SkipTaskSection
        projectId={PROJECT}
        taskId="t1"
        status="ready"
        mandatory={false}
        myRole="editor"
      />,
    );
    expect(screen.queryByText("Skip this task")).not.toBeInTheDocument();
  });
});
