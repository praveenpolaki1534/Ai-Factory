import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";

import type { SprintPlan } from "@/features/scope/sprints";
import { SprintPlanView } from "@/features/scope/SprintPlan";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const SCOPE_ID = "01a1a7f7-5555-7000-8000-000000000005";
const OPS = [
  "GET /api/v1/projects/{project_id}/scope/sprints",
  "POST /api/v1/projects/{project_id}/scope/{scope_id}/sprints",
];

function story(
  id: string,
  title: string,
  extra: Partial<SprintPlan["sprints"][number]["stories"][number]> = {},
) {
  return {
    item_id: id,
    requirement_id: `r-${id}`,
    requirement_key: `REQ-000${id}`,
    title,
    story: `As a customer, I want to ${title.toLowerCase()}.`,
    module_key: "orders",
    module_name: "Orders",
    size: "M",
    points: 2,
    priority: "must",
    acceptance: [`${title} works`, `${title} is saved`],
    roles: ["Customer"],
    pinned: false,
    tasks: [],
    ...extra,
  };
}

const SPRINT_ONE = {
  number: 1,
  points: 3,
  stories: [story("1", "Sign in", { size: "S", points: 1 }), story("2", "Place an order")],
  tasks: [],
  done: 0,
  total: 0,
  checkpoint: null,
};
const SPRINT_TWO = {
  number: 2,
  points: 2,
  stories: [story("3", "Track an order")],
  tasks: [],
  done: 0,
  total: 0,
  checkpoint: null,
};
const PLANNED: SprintPlan = {
  scope_id: SCOPE_ID,
  release: 1,
  capacity: 4,
  capacity_chosen: false,
  editable: true,
  run_id: null,
  run_no: null,
  run_status: null,
  foundation: [],
  sprints: [SPRINT_ONE, SPRINT_TWO],
};

const task = (id: string, title: string, status: string, role = "backend_dev") => ({
  id,
  key: id,
  title,
  role,
  task_type: "implement_backend",
  status,
});

const BUILDING: SprintPlan = {
  ...PLANNED,
  editable: false,
  run_id: "run-1",
  run_no: 1,
  run_status: "running",
  foundation: [task("design", "Architecture design", "completed", "architect")],
  sprints: [
    {
      ...SPRINT_ONE,
      stories: [
        story("1", "Sign in", {
          size: "S",
          points: 1,
          tasks: [task("t1", "Sign-in API", "completed")],
        }),
        story("2", "Place an order", { tasks: [task("t2", "Orders API", "running")] }),
      ],
      tasks: [task("t3", "Review the orders API", "pending", "code_reviewer")],
      done: 1,
      total: 3,
      checkpoint: null,
    },
    { ...SPRINT_TWO, total: 1 },
  ],
};

function renderView(canWrite = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [
      {
        path: "/projects/:projectId/scope",
        element: (
          <SprintPlanView
            projectId={PROJECT}
            phases={[1, 2]}
            initialPhase={1}
            canWrite={canWrite}
          />
        ),
      },
    ],
    { initialEntries: [`/projects/${PROJECT}/scope`] },
  );
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

describe("sprint plan", () => {
  it("shows the phase's stories by sprint, with their points and acceptance criteria", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/scope/sprints`]: { status: 200, body: PLANNED },
    });
    renderView();

    const first = await screen.findByRole("region", { name: "Sprint 1" });
    expect(within(first).getByText("3 / 4 points")).toBeInTheDocument();
    expect(within(first).getByRole("article", { name: "Sign in" })).toBeInTheDocument();
    expect(within(first).getByText("As a customer, I want to place an order.")).toBeInTheDocument();
    expect(within(first).getAllByText("2 acceptance criteria")).toHaveLength(2);
    expect(screen.getByRole("region", { name: "Sprint 2" })).toBeInTheDocument();
    expect(screen.getByText("2 sprints")).toBeInTheDocument();
    expect(screen.getByText("sized to the phase")).toBeInTheDocument();
  });

  it("moves a story to another sprint and changes the points a sprint holds", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/scope/sprints`]: { status: 200, body: PLANNED },
      [`POST ${BASE}/scope/${SCOPE_ID}/sprints`]: { status: 200, body: PLANNED },
    });
    renderView();

    const select = await screen.findByRole("combobox", { name: "Sprint of Track an order" });
    fireEvent.change(select, { target: { value: "1" } });
    const isSave = (r: { method: string; path: string }) =>
      r.method === "POST" && r.path === `${BASE}/scope/${SCOPE_ID}/sprints`;
    await waitFor(() => {
      expect(requests.filter(isSave)).toHaveLength(1);
    });
    expect(JSON.parse(requests.find(isSave)?.body ?? "{}")).toEqual({
      release: 1,
      capacity: null,
      moves: [{ id: "3", sprint_no: 1 }],
      reset: false,
    });

    fireEvent.change(screen.getByRole("textbox", { name: "Points per sprint" }), {
      target: { value: "6" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => {
      expect(requests.filter(isSave)).toHaveLength(2);
    });
    expect(JSON.parse(requests.filter(isSave)[1]?.body ?? "{}")).toMatchObject({ capacity: 6 });
  });

  it("shows each story's development tasks and the sprint's progress during the build", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/scope/sprints`]: { status: 200, body: BUILDING },
    });
    renderView();

    const first = await screen.findByRole("region", { name: "Sprint 1" });
    const signIn = within(first).getByRole("article", { name: "Sign in" });
    expect(within(signIn).getByText("Sign-in API")).toBeInTheDocument();
    expect(within(signIn).getByText("Done")).toBeInTheDocument();
    expect(within(first).getByText("1/3 tasks")).toBeInTheDocument();
    expect(within(first).getByText("In progress")).toBeInTheDocument();
    expect(within(first).getByText("Review the orders API")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Foundation" })).toHaveTextContent(
      "Architecture design",
    );
    // The build has started: nothing moves any more.
    expect(screen.queryByRole("combobox", { name: /Sprint of/ })).not.toBeInTheDocument();
    expect(screen.getByText(/its sprints are fixed/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the office" })).toBeInTheDocument();
  });
});
