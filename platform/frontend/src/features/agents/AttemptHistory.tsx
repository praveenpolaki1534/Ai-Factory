import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { useState } from "react";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { messageText } from "@/features/agents/transcript";
import { humanize, tierLabel } from "@/features/execution/roles";
import { formatCount, formatDateTime, formatDuration, secondsBetween } from "@/lib/format";
import { formatUsd } from "@/lib/money";
import { cn } from "@/lib/utils";

type Attempt = Schemas["AgentExecutionOut"];
type Message = Schemas["AgentMessageOut"];

const STATUS: Record<Attempt["status"], { tone: Tone; label: string }> = {
  running: { tone: "busy", label: "Running" },
  reported: { tone: "ok", label: "Reported" },
  needs_human_input: { tone: "warn", label: "Asked a question" },
  failed: { tone: "fail", label: "Failed" },
  cancelled: { tone: "idle", label: "Cancelled" },
  budget_denied: { tone: "warn", label: "Stopped by the budget" },
  interrupted: { tone: "warn", label: "Interrupted" },
};

/**
 * A role's attempts in a run with their transcript (13 §2.12, 02 §8.4): what the agent was told,
 * every tool call with its result, and what it reported. Stored after redaction; shown as plain
 * text only.
 */
export function AttemptHistory({
  projectId,
  role,
  runId,
}: {
  projectId: string;
  role: string;
  runId: string | null;
}) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/agent-executions");
  const attempts = useQuery({
    queryKey: ["project", projectId, "agent-executions", role, runId],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/agent-executions", {
          params: {
            path: { project_id: projectId },
            query: { role, limit: 50, ...(runId ? { run_id: runId } : {}) },
          },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
  });
  const [open, setOpen] = useState<string | null>(null);

  if (available === "missing") {
    return (
      <WaitingOnBackend
        compact
        operation="GET /api/v1/projects/{project_id}/agent-executions"
        feature="Attempt history"
        phase="P3"
      />
    );
  }
  if (attempts.isPending) return <Skeleton className="h-16" />;
  if (attempts.isError) {
    return <ProblemAlert error={attempts.error} onRetry={() => void attempts.refetch()} />;
  }
  const items = attempts.data.items;
  if (items.length === 0) return <p className="text-muted-foreground">No attempts yet.</p>;
  return (
    <ul className="divide-y divide-border rounded-md border border-border">
      {items.map((attempt) => {
        const expanded = open === attempt.id;
        const status = STATUS[attempt.status];
        return (
          <li key={attempt.id}>
            <button
              type="button"
              aria-expanded={expanded}
              className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-left hover:bg-muted"
              onClick={() => {
                setOpen(expanded ? null : attempt.id);
              }}
            >
              <ChevronRight
                aria-hidden="true"
                className={cn("size-4 shrink-0 transition-transform", expanded && "rotate-90")}
              />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{attempt.task_title}</span>
                <span className="block text-xs text-muted-foreground">
                  Attempt {attempt.attempt_no}
                  {attempt.attempt_kind === "initial" ? "" : ` (${attempt.attempt_kind})`}
                  {attempt.model ? ` · ${attempt.model}` : ""}
                  {attempt.tier ? ` · ${tierLabel(attempt.tier)}` : ""}
                  {attempt.escalated ? " · escalated" : ""}
                </span>
              </span>
              <span className="tabular text-xs text-muted-foreground">
                {formatCount(attempt.usage.input_tokens + attempt.usage.output_tokens)} tokens ·{" "}
                {formatUsd(attempt.usage.cost_usd)}
              </span>
              <StatusBadge tone={status.tone} label={status.label} />
            </button>
            {expanded ? <Transcript projectId={projectId} attempt={attempt} /> : null}
          </li>
        );
      })}
    </ul>
  );
}

function Transcript({ projectId, attempt }: { projectId: string; attempt: Attempt }) {
  const available = useEndpoint(
    "GET /api/v1/projects/{project_id}/agent-executions/{execution_id}/messages",
  );
  const messages = useInfiniteQuery({
    queryKey: ["project", projectId, "agent-messages", attempt.id],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/agent-executions/{execution_id}/messages", {
          params: {
            path: { project_id: projectId, execution_id: attempt.id },
            query: { limit: 100, ...(pageParam ? { cursor: pageParam } : {}) },
          },
          signal,
        }),
      ),
    getNextPageParam: (page) => page.next_cursor ?? null,
    enabled: canTry(available),
    // A running attempt keeps writing messages.
    refetchInterval: attempt.status === "running" ? 5_000 : false,
  });
  const items = messages.data?.pages.flatMap((p) => p.items) ?? [];
  const duration = formatDuration(secondsBetween(attempt.started_at, attempt.completed_at));
  return (
    <div className="space-y-3 border-t border-border bg-muted/30 px-3 py-3">
      <p className="text-xs text-muted-foreground">
        Started {formatDateTime(attempt.started_at)}
        {attempt.completed_at ? ` · took ${duration}` : ""} · {attempt.tool_calls} tool{" "}
        {attempt.tool_calls === 1 ? "call" : "calls"} in {attempt.tool_turns}{" "}
        {attempt.tool_turns === 1 ? "turn" : "turns"}
        {attempt.error_class ? ` · ${humanize(attempt.error_class).toLowerCase()}` : ""}
      </p>
      {available === "missing" ? (
        <WaitingOnBackend
          compact
          operation="GET /api/v1/projects/{project_id}/agent-executions/{execution_id}/messages"
          feature="The transcript"
          phase="P3"
        />
      ) : messages.isPending ? (
        <Skeleton className="h-24" />
      ) : messages.isError ? (
        <ProblemAlert error={messages.error} onRetry={() => void messages.refetch()} />
      ) : items.length === 0 ? (
        <p className="text-muted-foreground">Nothing recorded yet.</p>
      ) : (
        <ol
          className="space-y-2"
          aria-label={`Transcript of attempt ${String(attempt.attempt_no)}`}
        >
          {items.map((m) => (
            <MessageRow key={m.seq} message={m} />
          ))}
        </ol>
      )}
      {messages.hasNextPage ? (
        <Button
          size="sm"
          variant="outline"
          disabled={messages.isFetchingNextPage}
          onClick={() => void messages.fetchNextPage()}
        >
          {messages.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      ) : null}
    </div>
  );
}

const KIND: Record<string, string> = {
  system: "Setup",
  user: "Instructions",
  assistant: "Agent",
  tool_call: "Tool call",
  tool_result: "Tool result",
  report: "Report",
  request_change: "Change request",
  human_question: "Question",
  note: "Note",
};

function MessageRow({ message: m }: { message: Message }) {
  const body = messageText(m.content);
  const long = body.length > 600 || body.split("\n").length > 12;
  return (
    <li
      className={cn(
        "rounded-md border bg-card px-3 py-2 text-xs",
        m.is_error ? "border-destructive/50" : "border-border",
      )}
    >
      <p className="mb-1 flex flex-wrap items-center gap-2">
        <span className="font-semibold">{KIND[m.type] ?? humanize(m.type)}</span>
        {m.tool_name ? (
          <code className="font-mono text-muted-foreground">{m.tool_name}</code>
        ) : null}
        {m.is_error ? <span className="font-medium text-destructive">failed</span> : null}
        {m.duration_ms !== null ? (
          <span className="tabular ml-auto text-muted-foreground">{m.duration_ms} ms</span>
        ) : null}
      </p>
      {/* Plain text only: agent and tool output is untrusted and never rendered as markup. */}
      {long ? (
        <details>
          <summary className="cursor-pointer text-accent select-none">
            Show {formatCount(body.length)} characters
          </summary>
          <pre className="mt-1 max-h-80 overflow-auto font-mono whitespace-pre-wrap">{body}</pre>
        </details>
      ) : (
        <pre className="font-mono whitespace-pre-wrap">{body}</pre>
      )}
    </li>
  );
}
