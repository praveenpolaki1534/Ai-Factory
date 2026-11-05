import type { Tone } from "@/components/status";

/** `projects.status` (08 §A4) → badge tone and label. Unknown values are shown as sent. */
export function projectStatusTone(status: string): { tone: Tone; label: string } {
  switch (status) {
    case "created":
      return { tone: "idle", label: "Created" };
    case "analyzing":
      return { tone: "busy", label: "Analyzing" };
    case "planning":
      return { tone: "busy", label: "Planning" };
    case "architecture_ready":
      return { tone: "busy", label: "Architecture ready" };
    case "developing":
      return { tone: "busy", label: "Developing" };
    case "integrating":
      return { tone: "busy", label: "Integrating" };
    case "testing":
      return { tone: "busy", label: "Testing" };
    case "debugging":
      return { tone: "warn", label: "Debugging" };
    case "reviewing":
      return { tone: "busy", label: "Reviewing" };
    case "completed":
      return { tone: "ok", label: "Completed" };
    case "failed":
      return { tone: "fail", label: "Failed" };
    case "paused":
      return { tone: "warn", label: "Paused" };
    default:
      return { tone: "idle", label: status };
  }
}

/** `execution_runs.status` → badge. */
export function runStatusTone(status: string): { tone: Tone; label: string } {
  switch (status) {
    case "queued":
      return { tone: "idle", label: "Queued" };
    case "running":
      return { tone: "busy", label: "Running" };
    case "paused":
      return { tone: "warn", label: "Paused" };
    case "waiting_approval":
      return { tone: "warn", label: "Waiting for approval" };
    case "budget_exhausted":
      return { tone: "fail", label: "Budget exhausted" };
    case "completed":
      return { tone: "ok", label: "Completed" };
    case "failed":
      return { tone: "fail", label: "Failed" };
    case "cancelled":
      return { tone: "idle", label: "Cancelled" };
    default:
      return { tone: "idle", label: status };
  }
}

/** `execution_tasks.status` → badge. */
export function taskStatusTone(status: string): { tone: Tone; label: string } {
  switch (status) {
    case "pending":
      return { tone: "idle", label: "Pending" };
    case "ready":
      return { tone: "idle", label: "Ready" };
    case "running":
      return { tone: "busy", label: "Running" };
    case "waiting":
      return { tone: "warn", label: "Waiting" };
    case "retrying":
      return { tone: "warn", label: "Retrying" };
    case "completed":
      return { tone: "ok", label: "Completed" };
    case "failed":
      return { tone: "fail", label: "Failed" };
    case "blocked":
      return { tone: "fail", label: "Blocked" };
    case "cancelled":
      return { tone: "idle", label: "Cancelled" };
    case "skipped":
      return { tone: "idle", label: "Skipped" };
    default:
      return { tone: "idle", label: status };
  }
}
