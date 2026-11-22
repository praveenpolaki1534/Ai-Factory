import { isRecord } from "@/api/client";

export interface FailureMode {
  feature: string;
  mode: string;
  /** Whether the plan handles it; null when the review does not say. */
  handled: boolean | null;
}

export interface PlanReview {
  /** Null when the review did not measure it: nothing is claimed then. */
  featuresWithoutTests: string[] | null;
  tasksWithoutGates: string[] | null;
  /** The longest chain of tasks that wait for one another; null when not measured. */
  longestChain: number | null;
  failureModes: FailureMode[];
}

function strings(value: unknown): string[] | null {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : null;
}

/**
 * The deterministic review of a validated plan, as the run keeps it (`summary.plan_review`) and
 * the plan approval shows it (`details.plan_review`). Every field is optional; null when the
 * value is not a review at all.
 */
export function planReview(value: unknown): PlanReview | null {
  if (!isRecord(value)) return null;
  const failureModes: FailureMode[] = [];
  for (const item of Array.isArray(value.failure_modes) ? value.failure_modes : []) {
    if (!isRecord(item)) continue;
    const mode = typeof item.mode === "string" ? item.mode : "";
    const feature = typeof item.feature === "string" ? item.feature : "";
    if (mode === "" && feature === "") continue;
    failureModes.push({
      feature,
      mode,
      handled: typeof item.handled === "boolean" ? item.handled : null,
    });
  }
  const chain = value.longest_chain;
  return {
    featuresWithoutTests: strings(value.features_without_tests),
    tasksWithoutGates: strings(value.tasks_without_gates),
    longestChain: typeof chain === "number" && Number.isFinite(chain) ? chain : null,
    failureModes,
  };
}

function count(n: number, one: string, many: string): string {
  return `${String(n)} ${n === 1 ? one : many}`;
}

/** The review as one line of counts; null when it measured nothing. `clean`: nothing to act on. */
export function planReviewLine(review: PlanReview): { text: string; clean: boolean } | null {
  const untested = review.featuresWithoutTests?.length ?? null;
  const ungated = review.tasksWithoutGates?.length ?? null;
  const unhandled = review.failureModes.filter((m) => m.handled === false).length;
  const parts: string[] = [];
  if (untested !== null) {
    parts.push(count(untested, "feature without a test", "features without tests"));
  }
  if (ungated !== null) parts.push(count(ungated, "task without a gate", "tasks without gates"));
  if (review.longestChain !== null) {
    parts.push(`longest chain ${count(review.longestChain, "task", "tasks")}`);
  }
  if (review.failureModes.length > 0) {
    parts.push(
      count(review.failureModes.length, "failure mode", "failure modes") +
        (unhandled > 0 ? `, ${String(unhandled)} not handled` : ""),
    );
  }
  if (parts.length === 0) return null;
  const clean = (untested ?? 0) === 0 && (ungated ?? 0) === 0 && unhandled === 0;
  return { text: parts.join(" · "), clean };
}
