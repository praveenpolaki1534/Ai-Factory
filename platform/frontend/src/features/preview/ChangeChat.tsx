import { useQueryClient } from "@tanstack/react-query";
import {
  Check,
  CircleAlert,
  Factory,
  Loader2,
  MessageSquareText,
  RefreshCw,
  SendHorizontal,
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { useStartRun } from "@/features/execution/queries";
import { activeRun, useExecution } from "@/features/execution/store";
import {
  type Change,
  CHANGE_OPS,
  changeKeys,
  isActiveChange,
  ownWords,
  useChanges,
  useDecidePlan,
  withContext,
} from "@/features/preview/changes";
import { readableProblem } from "@/features/scope/queries";
import { formatTime } from "@/lib/format";
import { formatUsd } from "@/lib/money";
import { cn } from "@/lib/utils";

const EXAMPLES = [
  "Add a CSV export to the main table",
  "Show a chart of sign-ups per month on the dashboard",
  "Rename the Reports menu to Insights",
  "Make the sign-in page show our tagline bigger",
];

interface ChangeChatProps {
  projectId: string;
  canEdit: boolean;
  /** Restart the preview on the latest version (stop, then start from the checkpoint). */
  onShowNewVersion: () => void;
  showingNewVersion: boolean;
  onClose?: () => void;
}

/**
 * "Ask for changes": a conversation beside the running application. A person describes a change
 * in their own words; the platform plans it on the existing code (impact analysis first), shows
 * the plan for approval, builds it with its tests, and the preview restarts on the new version.
 * Each message is a `feature` run: nothing is built before its plan is approved.
 */
export function ChangeChat({
  projectId,
  canEdit,
  onShowNewVersion,
  showingNewVersion,
  onClose,
}: ChangeChatProps) {
  const headingId = useId();
  const client = useQueryClient();
  const { available, query } = useChanges(projectId);
  const start = useStartRun(projectId);
  const decide = useDecidePlan(projectId);
  const run = useExecution(activeRun);
  const [draft, setDraft] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const items = query.data?.items ?? [];
  const count = items.length;

  // Run events (started, waiting, completed) arrive live: read the conversation again.
  const runState = run ? `${run.id}:${run.status}` : "none";
  useEffect(() => {
    void client.invalidateQueries({ queryKey: changeKeys.list(projectId) });
  }, [client, projectId, runState]);
  useEffect(() => {
    const element = end.current;
    // jsdom has no scrollIntoView; every browser does.
    if (element && "scrollIntoView" in element) element.scrollIntoView({ block: "end" });
  }, [count]);

  const sendReason = !canEdit
    ? "Only project editors and maintainers can ask for changes."
    : run
      ? `Run #${String(run.run_no)} is going on; send the next change when it ends.`
      : null;

  const send = (text: string) => {
    const words = text.trim();
    if (!words || sendReason) return;
    start.mutation.mutate(
      { mode: "feature", prompt: withContext(words, items) },
      {
        onSuccess: (created) => {
          setDraft("");
          void client.invalidateQueries({ queryKey: changeKeys.list(projectId) });
          toast.ok(
            "Change requested",
            `Run #${String(created.run_no)} plans it on the existing code; you approve the plan before anything is built.`,
          );
        },
        onError: (error) => {
          toast.error("Could not ask for the change", readableProblem(error));
        },
      },
    );
  };

  return (
    <section aria-labelledby={headingId} className="flex min-h-0 flex-1 flex-col bg-card">
      <div className="flex items-start gap-2 border-b border-border px-4 py-3">
        <MessageSquareText aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-accent" />
        <div className="min-w-0 flex-1">
          <h2 id={headingId} className="font-semibold">
            Ask for changes
          </h2>
          <p className="text-xs text-muted-foreground">
            Describe what to change in your own words. The team plans it on the existing code, you
            approve the plan, and it is built and tested.
          </p>
        </div>
        {onClose ? (
          <Button size="sm" variant="ghost" aria-label="Close the change chat" onClick={onClose}>
            <X aria-hidden="true" className="size-4" />
          </Button>
        ) : null}
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-4" aria-live="polite">
        {available === "missing" ? (
          <WaitingOnBackend
            compact
            operation={CHANGE_OPS.list}
            feature="The change chat"
            phase="P4"
          />
        ) : query.isPending ? (
          <div className="space-y-2">
            <Skeleton className="h-12 w-3/4" />
            <Skeleton className="ml-auto h-16 w-4/5" />
          </div>
        ) : query.isError ? (
          <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
        ) : items.length === 0 ? (
          <EmptyChat disabled={sendReason !== null} onPick={setDraft} />
        ) : (
          <ol className="space-y-3">
            {items.map((change) => (
              <li key={change.run_id} className="space-y-2">
                <Mine change={change} />
                <Reply
                  projectId={projectId}
                  change={change}
                  canEdit={canEdit}
                  deciding={decide.mutation.isPending}
                  onDecide={(approve) => {
                    if (!change.approval_id) return;
                    decide.mutation.mutate(
                      {
                        approvalId: change.approval_id,
                        approve,
                        payloadSha256: change.approval_payload_sha256,
                      },
                      {
                        onSuccess: () => {
                          toast.ok(
                            approve ? "Plan approved" : "Plan rejected",
                            approve
                              ? "The change is being built; the preview shows it when it is done."
                              : "Nothing was built. Describe the change differently to try again.",
                          );
                        },
                        onError: (error) => {
                          toast.error("Could not record the decision", readableProblem(error));
                        },
                      },
                    );
                  }}
                  showingNewVersion={showingNewVersion}
                  onShowNewVersion={onShowNewVersion}
                  onAskAgain={() => {
                    setDraft(ownWords(change.request));
                  }}
                  latest={change === items[items.length - 1]}
                />
              </li>
            ))}
          </ol>
        )}
        <div ref={end} />
      </div>

      <form
        className="space-y-2 border-t border-border px-4 py-3"
        onSubmit={(event) => {
          event.preventDefault();
          send(draft);
        }}
      >
        <label className="sr-only" htmlFor={`${headingId}-draft`}>
          Describe a change
        </label>
        <textarea
          id={`${headingId}-draft`}
          value={draft}
          rows={3}
          maxLength={4000}
          disabled={!canEdit}
          placeholder="Describe a change: what to add, remove or make look different…"
          onChange={(e) => {
            setDraft(e.target.value);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              send(draft);
            }
          }}
          className="w-full resize-none rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none disabled:opacity-60"
        />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="min-w-0 flex-1 text-xs text-muted-foreground">
            {sendReason ?? "Ctrl+Enter sends. Each change spends the project's AI budget."}
          </p>
          {start.stages.feature ? (
            <Button
              type="submit"
              size="sm"
              disabled={sendReason !== null || draft.trim() === "" || start.mutation.isPending}
              className="bg-accent text-accent-foreground hover:bg-accent/90"
            >
              {start.mutation.isPending ? (
                <Loader2 aria-hidden="true" className="size-4 animate-spin" />
              ) : (
                <SendHorizontal aria-hidden="true" className="size-4" />
              )}
              Send
            </Button>
          ) : (
            <WaitingOnBackend
              compact
              operation="POST /api/v1/projects/{project_id}/features"
              feature="Asking for a change"
              phase="P4"
            />
          )}
        </div>
      </form>
    </section>
  );
}

function EmptyChat({ disabled, onPick }: { disabled: boolean; onPick: (text: string) => void }) {
  return (
    <div className="space-y-3 py-6 text-center">
      <MessageSquareText aria-hidden="true" className="mx-auto size-8 text-muted-foreground" />
      <p className="text-sm font-medium">What should change?</p>
      <p className="mx-auto max-w-xs text-xs text-muted-foreground">
        A new field or page, a different layout, a rule the app should follow: describe it like you
        would to a developer. For example:
      </p>
      <ul className="flex flex-wrap justify-center gap-1.5">
        {EXAMPLES.map((example) => (
          <li key={example}>
            <button
              type="button"
              disabled={disabled}
              onClick={() => {
                onPick(example);
              }}
              className="rounded-full border border-border px-2.5 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-60"
            >
              {example}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** What the person asked, as they wrote it. */
function Mine({ change }: { change: Change }) {
  return (
    <div className="ml-8 rounded-lg rounded-tr-sm bg-accent-soft px-3 py-2 text-sm">
      <p className="mb-0.5 text-xs text-muted-foreground">You · {formatTime(change.created_at)}</p>
      <p className="whitespace-pre-wrap break-words">{ownWords(change.request)}</p>
    </div>
  );
}

interface ReplyProps {
  projectId: string;
  change: Change;
  canEdit: boolean;
  deciding: boolean;
  onDecide: (approve: boolean) => void;
  latest: boolean;
  showingNewVersion: boolean;
  onShowNewVersion: () => void;
  onAskAgain: () => void;
}

/** What the platform did with it, from planning to the finished change. */
function Reply({
  projectId,
  change,
  canEdit,
  deciding,
  onDecide,
  latest,
  showingNewVersion,
  onShowNewVersion,
  onAskAgain,
}: ReplyProps) {
  const active = isActiveChange(change);
  let body: ReactNode;
  if (change.status === "waiting_approval" && change.approval_id) {
    body = (
      <>
        <p>
          {`The plan is ready: ${String(change.tasks_total)} task${change.tasks_total === 1 ? "" : "s"}, starting with an analysis of what the change touches. Approve it to start building.`}
        </p>
        <div className="flex flex-wrap gap-2 pt-1">
          {canEdit ? (
            <>
              <Button
                size="sm"
                disabled={deciding}
                className="bg-accent text-accent-foreground hover:bg-accent/90"
                onClick={() => {
                  onDecide(true);
                }}
              >
                <Check aria-hidden="true" className="size-4" /> Approve plan
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={deciding}
                onClick={() => {
                  onDecide(false);
                }}
              >
                Not this
              </Button>
            </>
          ) : null}
          <Link
            to={projectUrl(projectId, "tasks")}
            className="inline-flex h-8 items-center rounded-md px-2 text-sm text-accent hover:underline"
          >
            See the tasks
          </Link>
        </div>
      </>
    );
  } else if (change.status === "completed") {
    body = (
      <>
        <p>
          {`Done: ${String(change.tasks_done)} task${change.tasks_done === 1 ? "" : "s"}, ${String(change.changed_files.length)} file${change.changed_files.length === 1 ? "" : "s"} changed, the tests passed. Spent ${formatUsd(change.spent_usd)}.`}
        </p>
        {change.summaries.length > 0 ? (
          <ul className="list-disc space-y-0.5 pl-5 text-muted-foreground">
            {change.summaries.map((summary, index) => (
              <li key={`${String(index)}-${summary.slice(0, 24)}`}>
                {/* Clamped inside: on the item itself it would hide the bullet. */}
                <span className="line-clamp-3">{summary}</span>
              </li>
            ))}
          </ul>
        ) : null}
        {change.changed_files.length > 0 ? (
          <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer">Files changed</summary>
            <ul className="mt-1 space-y-0.5 font-mono break-all">
              {change.changed_files.map((path) => (
                <li key={path}>{path}</li>
              ))}
            </ul>
          </details>
        ) : null}
        {latest && canEdit ? (
          <Button
            size="sm"
            variant="outline"
            className="mt-1"
            disabled={showingNewVersion}
            onClick={onShowNewVersion}
          >
            {showingNewVersion ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <RefreshCw aria-hidden="true" className="size-4" />
            )}
            Show the new version
          </Button>
        ) : null}
      </>
    );
  } else if (change.status === "failed") {
    body = (
      <>
        <p className="flex items-start gap-1.5 text-destructive">
          <CircleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          {`It stopped${change.failure_reason ? `: ${change.failure_reason.replaceAll("_", " ")}` : ""}. Nothing unfinished was kept.`}
        </p>
        {canEdit ? (
          <Button size="sm" variant="outline" onClick={onAskAgain}>
            Ask again
          </Button>
        ) : null}
      </>
    );
  } else if (change.status === "cancelled") {
    body = <p className="text-muted-foreground">Cancelled. Nothing was changed.</p>;
  } else if (change.status === "budget_exhausted") {
    body = <p>Paused: the budget is used up. Raise it from the Inbox at the top of the page.</p>;
  } else if (change.status === "paused") {
    body = <p>Paused. Resume the run from the Virtual Office.</p>;
  } else if (change.tasks_total === 0) {
    body = <p>Planning the change: reading the code it touches…</p>;
  } else {
    const done = change.tasks_done;
    const total = Math.max(change.tasks_total, 1);
    body = (
      <>
        <p>{`Building: ${String(done)} of ${String(change.tasks_total)} tasks done.`}</p>
        <div
          role="progressbar"
          aria-label={`Change #${String(change.run_no)}`}
          aria-valuemin={0}
          aria-valuemax={change.tasks_total}
          aria-valuenow={done}
          className="h-1.5 overflow-hidden rounded-full bg-muted"
        >
          <div className="h-full bg-accent" style={{ width: `${String((done / total) * 100)}%` }} />
        </div>
      </>
    );
  }
  return (
    <div
      className={cn(
        "mr-8 space-y-1.5 rounded-lg rounded-tl-sm border border-border bg-background px-3 py-2 text-sm",
      )}
    >
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        {active ? (
          <Loader2 aria-hidden="true" className="size-3.5 animate-spin text-accent" />
        ) : (
          <Factory aria-hidden="true" className="size-3.5" />
        )}
        {`Factory · run #${String(change.run_no)}`}
      </p>
      {body}
      {active && change.questions_open > 0 ? (
        <p className="rounded-md bg-muted px-2 py-1 text-xs">
          {`The team asked ${change.questions_open === 1 ? "a question" : `${String(change.questions_open)} questions`}: answer in the Inbox at the top of the page.`}
        </p>
      ) : null}
    </div>
  );
}
