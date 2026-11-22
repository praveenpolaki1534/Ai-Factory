import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Run } from "@/api/contract";
import { createExecutionStore, ExecutionContext } from "@/features/execution/store";
import { RunSummary } from "@/features/office/RunSummary";
import { problem, stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const RUN: Run = {
  id: "r1",
  project_id: "p1",
  run_no: 3,
  kind: "feature",
  status: "completed",
  phase: null,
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
  started_at: "2026-11-17T10:00:00Z",
  completed_at: "2026-11-17T11:00:00Z",
  created_at: "2026-11-17T10:00:00Z",
  updated_at: "2026-11-17T11:00:00Z",
};

const OPS = [
  "GET /api/v1/projects/{project_id}/sources",
  "GET /api/v1/projects/{project_id}/runs/{run_id}/push",
  "POST /api/v1/projects/{project_id}/runs/{run_id}/push",
];

interface Setup {
  mode?: string;
  role?: string;
  sourceKind?: string;
  push?: Record<string, unknown>;
  answer?: { status: number; body?: unknown };
}

function setup({ mode = "extend", role = "maintainer", sourceKind = "git", push, answer }: Setup) {
  const requests = stubApi({
    ...catalogRoute(OPS),
    "GET /api/v1/projects/p1": {
      status: 200,
      body: { id: "p1", name: "HRMS", status: "completed", mode, my_role: role },
    },
    "GET /api/v1/projects/p1/sources": {
      status: 200,
      body: { items: [{ kind: sourceKind, status: "imported" }] },
    },
    "GET /api/v1/projects/p1/runs/r1/push": {
      status: 200,
      body: push ?? { status: "none", include_context: false },
    },
    "POST /api/v1/projects/p1/runs/r1/push": answer ?? {
      status: 202,
      body: { status: "queued", branch: "ai-factory/feature-3", include_context: false },
    },
  });
  const store = createExecutionStore("p1");
  store.setState({ run: RUN });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ExecutionContext.Provider value={store}>
        <RunSummary />
      </ExecutionContext.Provider>
    </QueryClientProvider>,
  );
  return requests;
}

describe("push to the source repository", () => {
  it("lets a maintainer push a completed extend feature to a new branch", async () => {
    const requests = setup({});
    const region = await screen.findByRole("region", { name: "Push to repository" });
    fireEvent.click(await within(region).findByRole("button", { name: /Push to a branch/ }));
    expect(within(region).getByLabelText("New branch")).toHaveAttribute(
      "placeholder",
      "ai-factory/feature-3",
    );
    const push = within(region).getByRole("button", { name: "Push" });
    expect(push).toBeDisabled(); // no token yet
    const token = within(region).getByLabelText("Access token");
    expect(token).toHaveAttribute("type", "password");
    fireEvent.change(token, { target: { value: "github_pat_secret" } });
    const [context, latest] = within(region).getAllByRole("checkbox");
    if (!context || !latest) throw new Error("the two choices are missing");
    fireEvent.click(context);
    fireEvent.click(latest);
    fireEvent.click(push);
    expect(await within(region).findByText(/Pushing to/)).toBeInTheDocument();
    const sent = requests.find((r) => r.method === "POST");
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({
      branch: null,
      username: null,
      token: "github_pat_secret",
      include_context: true,
      onto: "latest",
    });
  });

  it("shows the pushed branch and where to open the pull request", async () => {
    setup({
      push: {
        status: "pushed",
        branch: "ai-factory/feature-3",
        commit: "0123456789abcdef0123456789abcdef01234567",
        compare_url: "https://github.com/acme/hrms/compare/main...ai-factory/feature-3?expand=1",
        include_context: false,
      },
    });
    const region = await screen.findByRole("region", { name: "Push to repository" });
    expect(await within(region).findByText("(0123456)")).toBeInTheDocument();
    expect(within(region).getByRole("link", { name: /Open a pull request/ })).toHaveAttribute(
      "href",
      "https://github.com/acme/hrms/compare/main...ai-factory/feature-3?expand=1",
    );
    expect(within(region).queryByRole("button", { name: /Push/ })).toBeNull();
  });

  it("says why a push failed and offers another", async () => {
    setup({
      push: {
        status: "failed",
        branch: "ai-factory/feature-3",
        error: "a branch of that name already exists in the repository: choose another name",
        include_context: false,
      },
      answer: problem(422, "validation_error", "Invalid request"),
    });
    const region = await screen.findByRole("region", { name: "Push to repository" });
    expect(await within(region).findByRole("alert")).toHaveTextContent(
      "The push failed: a branch of that name already exists",
    );
    fireEvent.click(within(region).getByRole("button", { name: /Push again/ }));
    const token = within(region).getByLabelText("Access token");
    fireEvent.change(token, { target: { value: "github_pat_secret" } });
    fireEvent.click(within(region).getByRole("button", { name: "Push" }));
    expect(await within(region).findByText("Invalid request")).toBeInTheDocument();
    // The token is never kept once sent.
    await waitFor(() => {
      expect(within(region).getByLabelText("Access token")).toHaveValue("");
    });
  });

  it("is for maintainers only", async () => {
    setup({ role: "editor" });
    const region = await screen.findByRole("region", { name: "Push to repository" });
    expect(await within(region).findByRole("button", { name: /Push to a branch/ })).toBeDisabled();
  });

  it("is not offered for code that did not come from Git, nor outside extend projects", async () => {
    setup({ sourceKind: "zip" });
    expect(await screen.findByRole("heading", { name: /Run #3/ })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Push to repository" })).toBeNull();
    });
  });
});
