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
  /** Must-priority requirements whose `impl_status` is not `implemented`; null when unknown. */
  mustNotImplemented: number | null;
  openConflicts: number | null;
  failedTasks: number;
}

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
  // The badge follows the backend's verdict: `completed` already means every blocking gate passed.
  // The UI never adds conditions of its own; the signals above explain a "not ready" verdict, and
  // the delivery screen lists them as limitations either way.
  const ready = input.projectStatus === "completed" && run?.status === "completed";
  if (ready) return { ready, reasons: [] };
  if (reasons.length === 0) {
    reasons.push(`The project is ${humanize(input.projectStatus).toLowerCase()}, not completed.`);
  }
  return { ready, reasons };
}
