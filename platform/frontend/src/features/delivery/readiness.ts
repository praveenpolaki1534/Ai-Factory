/**
 * The Production-ready badge (FR-QG-03, 02 §8.8). A project is production-ready only when it is
 * `completed`, which the orchestrator sets only after every blocking gate of its mode passed. In
 * every other case the badge says "Not production-ready" and lists reasons taken from data:
 * never a guess, never a placeholder.
 */
import type { Run } from "@/api/contract";
import { humanize } from "@/features/execution/roles";

export interface GateRow {
  gateType: string;
  status: string;
  blocking: boolean | null;
  blockers: number | null;
}

export interface ReadinessInput {
  projectStatus: string;
  run: Pick<Run, "run_no" | "status" | "failure_reason"> | null;
  gates: readonly GateRow[];
  /** Must-priority requirements with no implementation (not `implemented` or `partial`); null
   * when unknown. */
  mustNotImplemented: number | null;
  /** Must-priority requirements built by completed tasks that no passing test verifies
   * (`partial`); null or absent when unknown. */
  mustUnverified?: number | null;
  openConflicts: number | null;
  failedTasks: number;
  /** The readiness scorecard of the current version and the backend's target (04 §10.8); null
   * while there is none. */
  score?: ReadinessScore | null;
}

export interface ReadinessScore {
  score: number;
  target: number;
  /** The automatic loop that raises a delivery to the target, when it ran. */
  loop: { status: string; round: number; max_rounds: number } | null;
}

const LOOP_WORKING = new Set(["queued", "scoring", "fixing"]);

export interface Readiness {
  ready: boolean;
  reasons: string[];
}

const PASS = new Set(["pass", "passed"]);
const FAIL = new Set(["fail", "failed", "error"]);
const RUNNING_RUN = new Set(["queued", "running", "paused", "waiting_approval"]);

export function gatePassed(status: string): boolean {
  return PASS.has(status);
}

export function gateFailed(status: string): boolean {
  return FAIL.has(status);
}

export function readiness(input: ReadinessInput): Readiness {
  const reasons: string[] = [];
  const { run } = input;
  if (!run) {
    reasons.push("No run has finished yet.");
  } else if (RUNNING_RUN.has(run.status)) {
    reasons.push(`Run #${String(run.run_no)} is still in progress.`);
  } else if (run.status === "budget_exhausted") {
    reasons.push(`Run #${String(run.run_no)} stopped when the budget ran out.`);
  } else if (run.status === "cancelled") {
    reasons.push(`Run #${String(run.run_no)} was cancelled.`);
  } else if (run.status === "failed") {
    reasons.push(
      `Run #${String(run.run_no)} failed${run.failure_reason ? `: ${humanize(run.failure_reason).toLowerCase()}` : ""}.`,
    );
  }
  for (const gate of input.gates) {
    if (gate.blocking !== false && gateFailed(gate.status)) {
      const blockers =
        gate.blockers && gate.blockers > 0 ? ` (${String(gate.blockers)} blocking findings)` : "";
      reasons.push(`The ${humanize(gate.gateType).toLowerCase()} gate failed${blockers}.`);
    }
  }
  if (input.mustNotImplemented !== null && input.mustNotImplemented > 0) {
    const n = input.mustNotImplemented;
    reasons.push(`${String(n)} must-have requirement${n === 1 ? " is" : "s are"} not implemented.`);
  }
  if (input.mustUnverified) {
    const n = input.mustUnverified;
    reasons.push(
      `${String(n)} must-have requirement${n === 1 ? " is" : "s are"} built but not verified by a test.`,
    );
  }
  if (input.openConflicts !== null && input.openConflicts > 0) {
    const n = input.openConflicts;
    reasons.push(`${String(n)} requirement conflict${n === 1 ? " is" : "s are"} unresolved.`);
  }
  if (input.failedTasks > 0) {
    const n = input.failedTasks;
    reasons.push(
      `${String(n)} task${n === 1 ? "" : "s"} failed or ${n === 1 ? "is" : "are"} blocked.`,
    );
  }
  // Before delivery the version must reach the readiness target: the target and the loop that
  // raises the version to it are the backend's (the scorecard API), not a rule of this screen.
  const score = input.score ?? null;
  const fixing = score?.loop != null && LOOP_WORKING.has(score.loop.status);
  if (score && fixing && score.loop) {
    reasons.push(
      score.loop.status === "fixing"
        ? `Production readiness is being raised to ${score.target.toFixed(1)}: round ${String(score.loop.round)} of ${String(score.loop.max_rounds)}.`
        : `Production readiness is being scored against the ${score.target.toFixed(1)} target.`,
    );
  } else if (score && score.score < score.target) {
    reasons.push(
      `Production readiness is ${score.score.toFixed(1)} of 10, under the ${score.target.toFixed(1)} target.`,
    );
  }
  // The badge follows the backend's verdict: `completed` already means every blocking gate passed,
  // and the scorecard says whether the version reached the target. The signals above explain a
  // "not ready" verdict, and the delivery screen lists them as limitations either way.
  const ready =
    input.projectStatus === "completed" &&
    run?.status === "completed" &&
    (score === null || (!fixing && score.score >= score.target));
  if (ready) return { ready, reasons: [] };
  if (reasons.length === 0) {
    reasons.push(`The project is ${humanize(input.projectStatus).toLowerCase()}, not completed.`);
  }
  return { ready, reasons };
}
