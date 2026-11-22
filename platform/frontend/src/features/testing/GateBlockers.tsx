import { Loader2 } from "lucide-react";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert } from "@/components/status";
import {
  blockersOf,
  GATE_DETAIL_OP,
  reasonOf,
  storyMetrics,
  type StoryMetrics,
  useGateDetail,
} from "@/features/testing/findings";

/** One gate result's blockers, read from its stored result when the row is opened. */
export function GateBlockers({ projectId, gateId }: { projectId: string; gateId: string }) {
  const detail = useGateDetail(projectId, gateId);
  if (detail.available === "missing") {
    return (
      <WaitingOnBackend compact operation={GATE_DETAIL_OP} feature="Gate blockers" phase="P4" />
    );
  }
  if (detail.query.isPending) {
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 aria-hidden="true" className="size-4 animate-spin" /> Loading blockers…
      </p>
    );
  }
  if (detail.query.isError) {
    return <ProblemAlert error={detail.query.error} onRetry={() => void detail.query.refetch()} />;
  }
  const result = detail.query.data.result;
  const blockers = blockersOf(result);
  const reason = reasonOf(result);
  const stories = detail.query.data.gate_type === "e2e_tests" ? storyMetrics(result) : null;
  return (
    <div className="space-y-2 text-sm [overflow-wrap:anywhere]">
      {reason ? <p className="text-muted-foreground">{reason}</p> : null}
      {stories ? <StoryNotes metrics={stories} /> : null}
      {blockers.length === 0 ? (
        reason || stories ? null : (
          <p className="text-muted-foreground">This result lists no blockers.</p>
        )
      ) : (
        <ul className="space-y-2">
          {blockers.map((blocker) => (
            <li key={blocker.key} className="rounded-md border border-border bg-card p-3">
              <p>{blocker.summary}</p>
              {blocker.where ? (
                <p className="mt-1 font-mono text-xs break-all text-muted-foreground">
                  {blocker.where}
                </p>
              ) : null}
              {blocker.excerpt ? (
                <pre className="ide-scroll mt-2 max-h-48 overflow-auto rounded bg-ide-bg p-2 font-mono text-xs whitespace-pre-wrap text-ide-foreground">
                  {blocker.excerpt}
                </pre>
              ) : null}
              {blocker.suggestedFix ? (
                <p className="mt-2 text-xs whitespace-pre-wrap">
                  <span className="font-medium">Suggested fix:</span> {blocker.suggestedFix}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const LISTED = 5;

/** What the story tests in a browser measured beyond pass and fail. */
function StoryNotes({ metrics }: { metrics: StoryMetrics }) {
  const wide = metrics.mobileOverflow;
  return (
    <ul aria-label="Story test notes" className="space-y-1 text-sm">
      {metrics.failingStories.length > 0 ? (
        <li>
          <span className="font-medium">Stories not verified:</span>{" "}
          {metrics.failingStories.join(", ")}
        </li>
      ) : null}
      {metrics.unclean > 0 ? (
        <li>
          <span className="tabular font-medium">{metrics.unclean}</span> failing test
          {metrics.unclean === 1 ? "" : "s"} ended on a screen with an uncaught error or a server
          error.
        </li>
      ) : null}
      {wide.length > 0 ? (
        <li className="text-warning">
          <span className="font-medium">Wider than a phone:</span>{" "}
          {wide
            .slice(0, LISTED)
            .map((w) => `${w.story || w.test || "a screen"} (${String(w.px)}px too wide)`)
            .join(", ")}
          {wide.length > LISTED ? ` and ${String(wide.length - LISTED)} more` : ""}. A hint for the
          design review, not a failure.
        </li>
      ) : null}
    </ul>
  );
}
