import { StatusBadge } from "@/components/status";
import { useExecution } from "@/features/execution/store";
import { humanize } from "@/features/execution/roles";
import { CHANGE_REPORT_KINDS } from "@/features/office/change-report";
import { ChangeReportPanel } from "@/features/office/ChangeReportPanel";
import { PushPanel } from "@/features/office/PushPanel";
import { planReview, planReviewLine } from "@/features/office/plan-review";
import { storyProof } from "@/features/office/story-proof";
import { runStatusTone } from "@/features/projects/project-status";
import { ConnectionBadge } from "@/features/workspace/ProjectWorkspace";
import { estimateText, forecastText, formatUsd, isEstimate } from "@/features/execution/estimate";
import { formatDuration, secondsBetween } from "@/lib/format";

/** Current run at a glance: number, status, phase, task progress, duration. */
export function RunSummary() {
  const run = useExecution((s) => s.run);
  const tasks = useExecution((s) => s.tasks);
  const projectId = useExecution((s) => s.projectId);
  const list = Object.values(tasks);
  const stopped = list.filter((t) => t.status === "failed" || t.status === "blocked");
  // A run completes only when its final checkpoint passes: a task still blocked or failed then
  // was replaced by other tasks during the run, so it is neither open work nor a failure.
  const finished = run?.status === "completed";
  const replaced = finished ? stopped.length : 0;
  const failed = finished ? 0 : stopped.length;
  const countable = list.filter(
    (t) => t.status !== "skipped" && t.status !== "cancelled" && !(finished && stopped.includes(t)),
  );
  const done = countable.filter((t) => t.status === "completed").length;
  const estimate = isEstimate(run?.estimate) ? estimateText(run.estimate) : null;
  // An active run says where it is heading; a finished one, what it was expected to cost.
  const heading = !finished && run?.forecast ? forecastText(run.forecast) : null;
  const costTitle = [
    heading ? `Heading for ${heading.range}: ${heading.detail}` : null,
    estimate ? `Expected ${estimate.range}, ${estimate.detail}` : null,
  ]
    .filter(Boolean)
    .join(". ");
  const pct = countable.length > 0 ? Math.round((done / countable.length) * 100) : 0;
  if (!run) {
    return (
      <section className="rounded-lg border border-border bg-card p-4 text-sm">
        <div className="flex items-center justify-between gap-3">
          <h2 className="font-semibold">No runs yet</h2>
          <ConnectionBadge />
        </div>
        <p className="mt-1 text-muted-foreground">
          Start Factory from the top bar to put the agents to work.
        </p>
      </section>
    );
  }
  const status = runStatusTone(run.status);
  const proof = storyProof(run.summary);
  const stories = proof ? proof.verified + proof.failing.length : 0;
  const review = planReview(run.summary.plan_review);
  const reviewLine = review ? planReviewLine(review) : null;
  return (
    <section
      aria-label="Current run"
      className="space-y-3 rounded-lg border border-border bg-card p-4 text-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">
          Run #{run.run_no}{" "}
          <span className="font-normal text-muted-foreground">{humanize(run.kind)}</span>
        </h2>
        <div className="flex items-center gap-2">
          <StatusBadge tone={status.tone} label={status.label} />
          <ConnectionBadge />
        </div>
      </div>
      <div
        role="progressbar"
        aria-label="Run progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        className="h-2 overflow-hidden rounded-full bg-muted"
      >
        <div
          className="h-full rounded-full bg-accent transition-[width] duration-500"
          style={{ width: `${String(pct)}%` }}
        />
      </div>
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div>
          <dt className="text-xs text-muted-foreground">Phase</dt>
          <dd className="font-medium">
            {/* The phase is the last one the run was in; a completed run is past it. */}
            {finished ? "Completed" : run.phase ? humanize(run.phase) : "–"}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Tasks</dt>
          <dd className="tabular font-medium">
            {done}/{countable.length}
            {failed > 0 ? <span className="text-destructive"> ({failed} failed)</span> : null}
            {replaced > 0 ? (
              <span className="text-muted-foreground"> ({replaced} replaced)</span>
            ) : null}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Duration</dt>
          <dd className="tabular font-medium">
            {formatDuration(secondsBetween(run.started_at, run.completed_at))}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Cost</dt>
          <dd className="tabular font-medium" title={costTitle || undefined}>
            {run.budget ? formatUsd(run.budget.spent_usd) : "–"}
            {heading ? (
              <span className="block text-xs font-normal text-muted-foreground">
                heading for {heading.range}
              </span>
            ) : estimate ? (
              <span className="block text-xs font-normal text-muted-foreground">
                expected {estimate.range}
              </span>
            ) : null}
          </dd>
        </div>
      </dl>
      {proof ? (
        <p aria-label="Stories verified in a browser" className="text-sm">
          {stories > 0 ? (
            <>
              <span className="tabular font-medium">
                {proof.verified} of {stories}
              </span>{" "}
              {stories === 1 ? "story" : "stories"} verified in a browser
              {proof.failing.length > 0 ? (
                <span className="text-warning">
                  {" "}
                  · not verified: {proof.failing.slice(0, 6).join(", ")}
                  {proof.failing.length > 6 ? ` and ${String(proof.failing.length - 6)} more` : ""}
                </span>
              ) : null}
            </>
          ) : (
            <span className="text-warning">
              No story was verified in a browser{proof.notRun ? `: ${proof.notRun}` : ""}
            </span>
          )}
        </p>
      ) : null}
      {reviewLine ? (
        <p aria-label="Plan review" className="text-sm">
          <span className="font-medium">Plan review:</span>{" "}
          <span className={reviewLine.clean ? undefined : "text-warning"}>{reviewLine.text}</span>
        </p>
      ) : null}
      {projectId &&
      CHANGE_REPORT_KINDS.has(run.kind) &&
      (run.status === "completed" || run.status === "failed") ? (
        <ChangeReportPanel projectId={projectId} runId={run.id} runNo={run.run_no} />
      ) : null}
      {projectId && run.kind === "feature" && run.status === "completed" ? (
        <PushPanel projectId={projectId} runId={run.id} runNo={run.run_no} />
      ) : null}
    </section>
  );
}
