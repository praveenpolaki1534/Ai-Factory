import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";

import type { EventEnvelope } from "@/api/contract";
import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import {
  createExecutionStore,
  executionActions,
  type ExecutionStore,
} from "@/features/execution/store";
import { LogsPage } from "@/features/logs/LogsPage";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

vi.mock("@/features/logs/terminal-runtime", () => ({
  createTerminal: () => ({
    write: vi.fn(),
    onData: vi.fn(),
    fit: () => ({ cols: 80, rows: 24 }),
    focus: vi.fn(),
    dispose: vi.fn(),
  }),
}));

const PROJECT = "01a1a7f7-1111-7000-8000-000000000002";
const BASE = `/api/v1/projects/${PROJECT}`;
const PROJECT_BODY = { id: PROJECT, name: "Shopfront", my_role: "editor", status: "developing" };

function logEvent(id: string, data: Record<string, unknown>): EventEnvelope {
  return {
    id,
    type: "log.lines",
    ts: "2026-11-05T10:15:30.123Z",
    project_id: PROJECT,
    run_id: null,
    task_id: null,
    data,
  };
}

function renderLogs(store: ExecutionStore) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [{ path: "/projects/:projectId/logs", element: <LogsPage /> }],
    {
      initialEntries: [`/projects/${PROJECT}/logs`],
    },
  );
  render(
    <QueryClientProvider client={client}>
      <StaticExecutionProvider store={store}>
        <RouterProvider router={router} />
      </StaticExecutionProvider>
    </QueryClientProvider>,
  );
}

describe("logs page", () => {
  it("shows live log.lines from the event stream, with stderr marked and a search filter", async () => {
    stubApi({ ...catalogRoute([]), [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY } });
    const store = createExecutionStore(PROJECT);
    executionActions.apply(store, [
      logEvent("10", {
        source: "sandbox",
        sandbox_id: "sb_task",
        exec_id: "exec_1",
        stream: "stdout",
        first_seq: 0,
        lines: ["npm ci", "added 812 packages"],
      }),
      logEvent("11", {
        source: "sandbox",
        sandbox_id: "sb_task",
        exec_id: "exec_1",
        stream: "stderr",
        first_seq: 2,
        lines: ["npm warn deprecated inflight@1.0.6"],
      }),
      logEvent("12", {
        source: "agent",
        sandbox_id: null,
        exec_id: null,
        stream: "stdout",
        first_seq: 0,
        lines: ["planning edits"],
      }),
    ]);
    renderLogs(store);

    const log = await screen.findByRole("log", { name: "Log lines" });
    expect(within(log).getByText("npm ci")).toBeInTheDocument();
    expect(within(log).getByText("npm warn deprecated inflight@1.0.6")).toBeInTheDocument();
    expect(within(log).getByText("stderr")).toBeInTheDocument();
    expect(await screen.findByText(/Showing live lines only/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Search log lines"), { target: { value: "packages" } });
    expect(within(log).getByText("added 812 packages")).toBeInTheDocument();
    expect(within(log).queryByText("npm ci")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Search log lines"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("tab", { name: /Agents/ }));
    const agentLog = screen.getByRole("log", { name: "Log lines" });
    expect(within(agentLog).getByText("planning edits")).toBeInTheDocument();
    expect(within(agentLog).queryByText("npm ci")).not.toBeInTheDocument();
  });

  it("files a command's output by its gate when the event arrives at the command's end", async () => {
    stubApi({ ...catalogRoute([]), [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY } });
    const store = createExecutionStore(PROJECT);
    // What the backend emits when a command ends: its combined output, with the gate it ran for.
    executionActions.apply(store, [
      logEvent("20", {
        source: "sandbox",
        sandbox_id: "sb_task",
        exec_id: "exec_tests",
        stream: "combined",
        gate_type: "unit_tests",
        first_seq: 0,
        lines: ["2 passed in 0.41s"],
      }),
      logEvent("21", {
        source: "sandbox",
        sandbox_id: "sb_task",
        exec_id: "exec_compile",
        stream: "combined",
        gate_type: "compile",
        first_seq: 0,
        lines: ["Compiling app"],
      }),
    ]);
    renderLogs(store);

    await screen.findByRole("log", { name: "Log lines" });
    fireEvent.click(screen.getByRole("tab", { name: /Tests/ }));
    const tests = screen.getByRole("log", { name: "Log lines" });
    expect(within(tests).getByText("2 passed in 0.41s")).toBeInTheDocument();
    expect(within(tests).queryByText("Compiling app")).not.toBeInTheDocument();
  });

  it("opens the preview terminal with a one-time ticket and explains the close reason", async () => {
    const sockets: FakeSocket[] = [];
    class FakeSocket {
      static readonly OPEN = 1;
      readyState = 0;
      sent: string[] = [];
      onopen: (() => void) | null = null;
      onmessage: ((event: MessageEvent) => void) | null = null;
      onclose: ((event: CloseEvent) => void) | null = null;
      constructor(readonly url: string) {
        sockets.push(this);
      }
      send(data: string) {
        this.sent.push(data);
      }
      close() {
        this.readyState = 3;
      }
    }
    vi.stubGlobal("WebSocket", FakeSocket);
    const requests = stubApi({
      ...catalogRoute([
        "GET /api/v1/projects/{project_id}/preview",
        "POST /api/v1/projects/{project_id}/sandboxes/{sandbox_id}/terminal/ticket",
      ]),
      [`GET ${BASE}`]: { status: 200, body: PROJECT_BODY },
      [`GET ${BASE}/preview`]: {
        status: 200,
        body: { sandbox: { id: "sb_pv", status: "running" }, sessions: [] },
      },
      [`POST ${BASE}/sandboxes/sb_pv/terminal/ticket`]: {
        status: 200,
        body: { ticket: "tkt_1", expires_in: 30 },
      },
    });
    renderLogs(createExecutionStore(PROJECT));

    fireEvent.click(await screen.findByRole("tab", { name: "Terminal" }));
    expect(await screen.findByText(/Sessions are recorded/)).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Open terminal" }));

    await vi.waitFor(() => {
      expect(sockets).toHaveLength(1);
    });
    const socket = sockets[0];
    if (!socket) throw new Error("no socket");
    expect(socket.url).toBe(
      `ws://${window.location.host}${BASE}/sandboxes/sb_pv/terminal?ticket=tkt_1`,
    );
    expect(
      requests.some(
        (r) => r.method === "POST" && r.path === `${BASE}/sandboxes/sb_pv/terminal/ticket`,
      ),
    ).toBe(true);

    act(() => {
      socket.readyState = 1;
      socket.onopen?.();
    });
    expect(socket.sent.map((s) => JSON.parse(s) as unknown)).toContainEqual({
      t: "resize",
      cols: 80,
      rows: 24,
    });

    act(() => {
      socket.onclose?.({ code: 4408 } as CloseEvent);
    });
    expect(
      await screen.findByText("The session closed after 15 minutes without input."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open a new session" })).toBeInTheDocument();
  });
});
