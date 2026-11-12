import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AttemptHistory } from "@/features/agents/AttemptHistory";
import { messageText } from "@/features/agents/transcript";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-0000000000a1";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "GET /api/v1/projects/{project_id}/agent-executions",
  "GET /api/v1/projects/{project_id}/agent-executions/{execution_id}/messages",
];

const ATTEMPT = {
  id: "e1",
  run_id: "r1",
  task_id: "t1",
  task_key: "backend.orders.api",
  task_title: "Orders API",
  role: "backend_dev",
  execution_no: 2,
  attempt_no: 2,
  attempt_kind: "retry",
  status: "reported",
  error_class: null,
  model: "claude-sonnet-5-5",
  provider: "anthropic",
  tier: "t2_balanced",
  effort: "medium",
  escalated: false,
  tool_turns: 2,
  tool_calls: 1,
  usage: {
    input_tokens: 1200,
    output_tokens: 300,
    cache_read_input_tokens: 0,
    cache_write_input_tokens: 0,
    cost_usd: "0.012000",
  },
  started_at: "2026-11-12T10:00:00.000Z",
  completed_at: "2026-11-12T10:01:30.000Z",
  error: null,
};

function message(seq: number, type: string, content: unknown, extra: Record<string, unknown> = {}) {
  return {
    seq,
    type,
    tool_name: null,
    tool_call_id: null,
    content,
    content_tokens: null,
    is_error: false,
    duration_ms: null,
    created_at: "2026-11-12T10:00:00.000Z",
    ...extra,
  };
}

function renderHistory(ops: string[] = OPS) {
  const requests = stubApi({
    ...catalogRoute(ops),
    [`GET ${BASE}/agent-executions`]: {
      status: 200,
      body: { items: [ATTEMPT], next_cursor: null },
    },
    [`GET ${BASE}/agent-executions/e1/messages`]: {
      status: 200,
      body: {
        items: [
          message(0, "system", { playbook_role: "backend_dev", prefix_sha256: "abc" }),
          message(1, "user", { text: "Build the orders API." }),
          message(
            2,
            "tool_call",
            { input: { path: "app/orders.py" } },
            { tool_name: "fs.write_new" },
          ),
          message(
            3,
            "tool_result",
            { error: "lease held by another task" },
            {
              tool_name: "fs.write_new",
              is_error: true,
              duration_ms: 12,
            },
          ),
          message(4, "assistant", [{ type: "text", text: "<b>Done</b>, the API is written." }]),
        ],
        next_cursor: null,
      },
    },
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <AttemptHistory projectId={PROJECT} role="backend_dev" runId="r1" />
    </QueryClientProvider>,
  );
  return requests;
}

describe("attempt history", () => {
  it("reads stored message contents in their three shapes", () => {
    expect(messageText({ text: "Hello" })).toBe("Hello");
    expect(
      messageText([
        { type: "text", text: "One" },
        { type: "tool_use", name: "x" },
      ]),
    ).toContain('One\n\n{\n  "type": "tool_use"');
    expect(messageText({ truncated: true, sha256: "s", head: "start" })).toContain("start\n… (cut");
    expect(messageText({ input: { path: "a.py" } })).toBe(
      '{\n  "input": {\n    "path": "a.py"\n  }\n}',
    );
  });

  it("lists attempts and opens the transcript as plain text", async () => {
    const requests = renderHistory();
    const row = await screen.findByRole("button", { name: /Orders API/ });
    expect(row).toHaveTextContent("Attempt 2 (retry) · claude-sonnet-5-5 · Balanced");
    expect(row).toHaveTextContent("1,500 tokens · $0.012");
    expect(within(row).getByText("Reported")).toBeInTheDocument();
    // The attempts are asked for by role and run.
    const list = requests.find((r) => r.path === `${BASE}/agent-executions`);
    expect(list?.search).toContain("role=backend_dev");
    expect(list?.search).toContain("run_id=r1");
    // Nothing is fetched until a person opens an attempt.
    expect(requests.some((r) => r.path.endsWith("/messages"))).toBe(false);

    fireEvent.click(row);
    const transcript = await screen.findByRole("list", { name: "Transcript of attempt 2" });
    expect(within(transcript).getByText("Build the orders API.")).toBeInTheDocument();
    expect(within(transcript).getAllByText("fs.write_new", { selector: "code" })).toHaveLength(2);
    expect(within(transcript).getByText("failed")).toBeInTheDocument();
    // Markup in agent output stays text.
    expect(within(transcript).getByText("<b>Done</b>, the API is written.")).toBeInTheDocument();
    expect(transcript.querySelector("b")).toBeNull();
  });

  it("names the transcript endpoint when only the attempt list is served", async () => {
    renderHistory([OPS[0] ?? ""]);
    fireEvent.click(await screen.findByRole("button", { name: /Orders API/ }));
    expect(await screen.findByText(/The transcript arrives in P3/)).toBeInTheDocument();
  });
});
