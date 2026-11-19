import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Demo } from "@/features/delivery/demos";
import { PhaseDemoSection } from "@/features/delivery/PhaseDemo";
import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import { createExecutionStore } from "@/features/execution/store";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const FILES = `${BASE}/demos/run-3/files`;
const OPS = [
  "GET /api/v1/projects/{project_id}/demos",
  "POST /api/v1/projects/{project_id}/tests/run",
];

const DEMO: Demo = {
  run_id: "run-3",
  run_no: 3,
  run_kind: "build",
  release: 1,
  recorded_at: "2026-11-19T10:00:00.000Z",
  commit: "abc123def456",
  status: "fail",
  passed: 1,
  failed: 1,
  clips: [
    {
      story: "REQ-0001",
      title: "REQ-0001 Sign in",
      test: "test_sign_in",
      status: "pass",
      error: null,
      duration_ms: 8000,
      video_url: `${FILES}/001.webm`,
      screenshot_url: null,
      steps: [
        {
          text: "AC-0001.1 The form asks for an email",
          ok: true,
          at_ms: 1800,
          screenshot_url: `${FILES}/001-01.png`,
        },
        {
          text: "AC-0001.2 The person reaches the app",
          ok: true,
          at_ms: 5200,
          screenshot_url: `${FILES}/001-02.png`,
        },
      ],
    },
    {
      story: "REQ-0003",
      title: "REQ-0003 Place an order",
      test: "test_place_an_order",
      status: "fail",
      error: "TimeoutError: waiting for get_by_role('button', name='Place order')",
      duration_ms: 12000,
      video_url: null,
      screenshot_url: null,
      steps: [
        {
          text: "AC-0003.1 A product goes into the cart",
          ok: true,
          at_ms: 1000,
          screenshot_url: `${FILES}/002-01.png`,
        },
        {
          text: "AC-0003.2 The order is placed",
          ok: false,
          at_ms: 6000,
          screenshot_url: `${FILES}/002-02.png`,
        },
      ],
    },
  ],
};

function renderSection(canEdit = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={createExecutionStore(PROJECT)}>
        <PhaseDemoSection projectId={PROJECT} canEdit={canEdit} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
}

describe("phase demo", () => {
  it("plays each story's clip, with its acceptance criteria as chapters", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/demos`]: { status: 200, body: { items: [DEMO] } },
    });
    renderSection();

    expect(await screen.findByText("1 of 2 stories pass")).toBeInTheDocument();
    expect(screen.getByText("Phase 1 (MVP)")).toBeInTheDocument();
    const video = screen.getByLabelText<HTMLVideoElement>("Demo of REQ-0001 Sign in");
    expect(video).toHaveAttribute("src", `${FILES}/001.webm`);
    const criteria = screen.getByRole("list", { name: "Acceptance criteria" });
    fireEvent.click(within(criteria).getByRole("button", { name: /The person reaches the app/ }));
    expect(video.currentTime).toBeCloseTo(5.2);

    // A story that failed shows where it stopped and why.
    fireEvent.click(screen.getByRole("button", { name: /REQ-0003 Place an order/ }));
    expect(screen.getByRole("alert")).toHaveTextContent("TimeoutError");
    expect(screen.getByAltText("Where REQ-0003 Place an order stopped")).toHaveAttribute(
      "src",
      `${FILES}/002-02.png`,
    );
  });

  it("records the demo again on the current code", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/demos`]: { status: 200, body: { items: [] } },
      [`POST ${BASE}/tests/run`]: {
        status: 202,
        body: { id: "run-9", run_no: 9, kind: "test", status: "queued" },
      },
    });
    renderSection();

    expect(await screen.findByText(/No demo yet/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Record again" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST" && r.path === `${BASE}/tests/run`)).toBe(
        true,
      );
    });
    const post = requests.find((r) => r.method === "POST" && r.path === `${BASE}/tests/run`);
    expect(JSON.parse(post?.body ?? "{}")).toEqual({ suites: ["e2e"], ref: "head" });
  });

  it("does not let a viewer record", async () => {
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/demos`]: { status: 200, body: { items: [DEMO] } },
    });
    renderSection(false);

    expect(await screen.findByRole("button", { name: "Record again" })).toBeDisabled();
  });
});
