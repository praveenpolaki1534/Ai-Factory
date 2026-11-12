import type { Tone } from "@/components/status";

/** `req_status` (05 §4.3) → badge. */
export function reqStatusTone(status: string): { tone: Tone; label: string } {
  switch (status) {
    case "draft":
      return { tone: "idle", label: "Draft" };
    case "confirmed":
      return { tone: "ok", label: "Confirmed" };
    case "conflicting":
      return { tone: "fail", label: "Conflicting" };
    case "duplicate":
      return { tone: "idle", label: "Duplicate" };
    case "rejected":
      return { tone: "idle", label: "Rejected" };
    case "superseded":
      return { tone: "idle", label: "Superseded" };
    default:
      return { tone: "idle", label: status };
  }
}

/** `impl_status`, computed from gate evidence (08 §B4) → badge. */
export function implStatusTone(status: string): { tone: Tone; label: string } {
  switch (status) {
    case "implemented":
      return { tone: "ok", label: "Implemented" };
    case "partial":
      return { tone: "warn", label: "Partial" };
    case "not_implemented":
      return { tone: "idle", label: "Not implemented" };
    case "blocked":
      return { tone: "fail", label: "Blocked" };
    case "needs_human_input":
      return { tone: "warn", label: "Needs your input" };
    default:
      return { tone: "idle", label: status };
  }
}

export const KIND_LABEL: Record<string, string> = {
  functional: "Functional",
  non_functional: "Non-functional",
  constraint: "Constraint",
  user_story: "User story",
  acceptance_criterion: "Acceptance criterion",
};

export const PRIORITY_LABEL: Record<string, string> = {
  must: "Must",
  should: "Should",
  could: "Could",
  wont: "Won't",
};
