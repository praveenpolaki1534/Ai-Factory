import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ScopeQuestion } from "@/features/scope/questions";
import { ScopeQuestions } from "@/features/scope/ScopeQuestions";
import { stubApi } from "@/test/api-stub";
import { catalogRoute } from "@/test/catalog";

const PROJECT = "01a1a7f7-1111-7000-8000-000000000001";
const BASE = `/api/v1/projects/${PROJECT}`;
const OPS = [
  "GET /api/v1/projects/{project_id}/scope/questions",
  "POST /api/v1/projects/{project_id}/scope/questions/{question_id}/answer",
];

function question(id: string, extra: Partial<ScopeQuestion>): ScopeQuestion {
  return {
    id,
    kind: "ambiguity",
    requirement_keys: ["REQ-0007"],
    question: 'REQ-0007 "Refunds": what should the refund window be?',
    options: [],
    default_option: null,
    note: "The refund window is not specified.",
    status: "open",
    answer: null,
    answered_by: null,
    answered_at: null,
    created_at: "2026-11-23T10:00:00Z",
    ...extra,
  };
}

const WINDOW = question("q1", {});
const CONFLICT = question("q2", {
  kind: "conflict",
  requirement_keys: ["REQ-0003", "REQ-0004"],
  question: "REQ-0003 and REQ-0004 disagree (8 vs 12). Which statement holds?",
  options: [
    { id: "req-0003", label: "REQ-0003: Passwords have at least 8 characters" },
    { id: "req-0004", label: "REQ-0004: Passwords have at least 12 characters" },
  ],
  note: null,
});

function renderQuestions(canWrite = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ScopeQuestions projectId={PROJECT} canWrite={canWrite} />
    </QueryClientProvider>,
  );
}

describe("questions about the requirements", () => {
  it("asks each open question and sends the chosen statement of a conflict", async () => {
    let items = [WINDOW, CONFLICT];
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/scope/questions`]: () => ({
        status: 200,
        body: { items, open: items.filter((q) => q.status === "open").length },
      }),
      [`POST ${BASE}/scope/questions/q2/answer`]: () => {
        items = [WINDOW];
        return { status: 200, body: { ...CONFLICT, status: "answered" } };
      },
    });
    renderQuestions();

    expect(await screen.findByText("2 open")).toBeInTheDocument();
    const card = (await screen.findByText(CONFLICT.question)).closest("form");
    if (!card) throw new Error("the conflict has no form");
    // A conflict needs a statement: the answer is not offered before one is chosen.
    expect(within(card).getByRole("button", { name: "Answer" })).toBeDisabled();
    fireEvent.click(within(card).getByLabelText(/REQ-0004/));
    fireEvent.click(within(card).getByRole("button", { name: "Answer" }));

    await waitFor(() => {
      expect(screen.queryByText(CONFLICT.question)).not.toBeInTheDocument();
    });
    const sent = requests.find((r) => r.method === "POST");
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({ option_id: "req-0004", text: null });
    expect(screen.getByText("1 open")).toBeInTheDocument();
  });

  it("takes a free answer for an ambiguity without suggested answers", async () => {
    const requests = stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/scope/questions`]: { status: 200, body: { items: [WINDOW], open: 1 } },
      [`POST ${BASE}/scope/questions/q1/answer`]: {
        status: 200,
        body: { ...WINDOW, status: "answered" },
      },
    });
    renderQuestions();

    fireEvent.change(await screen.findByLabelText("Your answer"), {
      target: { value: "  14 days  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Answer" }));
    await waitFor(() => {
      expect(requests.some((r) => r.method === "POST")).toBe(true);
    });
    const sent = requests.find((r) => r.method === "POST");
    expect(JSON.parse(sent?.body ?? "{}")).toEqual({ option_id: null, text: "14 days" });
  });

  it("shows what is assumed after approval and lets viewers only read", async () => {
    const assumed = question("q3", {
      status: "assumed",
      answer: { assumption: "not decided: the simplest reading applies" },
    });
    stubApi({
      ...catalogRoute(OPS),
      [`GET ${BASE}/scope/questions`]: { status: 200, body: { items: [assumed], open: 0 } },
    });
    renderQuestions(false);

    expect(await screen.findByText("1 assumed")).toBeInTheDocument();
    expect(
      screen.getByText("Assumed for now: not decided: the simplest reading applies"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Answer" })).not.toBeInTheDocument();
  });

  it("stays away when there is nothing to ask or the API does not serve questions", async () => {
    const requests = stubApi({
      ...catalogRoute([]),
    });
    renderQuestions();
    await waitFor(() => {
      expect(requests.some((r) => r.path === "/api/v1/openapi.json")).toBe(true);
    });
    expect(screen.queryByText("Questions about the requirements")).not.toBeInTheDocument();
    expect(requests.every((r) => !r.path.endsWith("/scope/questions"))).toBe(true);
  });
});
