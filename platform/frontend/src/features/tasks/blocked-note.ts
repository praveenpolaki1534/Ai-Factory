/**
 * What a task's `blocked_reason` means to a person, and what Retry does about it.
 *
 * A task blocked by a dependency (`dependency_failed:<key>`, `dependency_blocked:<key>`) never
 * ran: retrying it retries the task it waits on (the api follows the chain to the one that failed).
 */
export interface BlockedNote {
  text: string;
  /** The task this one waits on, when a dependency blocks it. */
  upstream: string | null;
}

const OWN_REASONS: Record<string, string> = {
  stagnation: "It failed twice with the same error, so it stopped before another attempt.",
  attempts_exhausted: "It used all its attempts.",
  retry_budget_exhausted: "It used the tokens set aside for retries.",
  task_timeout: "It used its total time across all attempts.",
  manual_skip: "Skipped by a person.",
};

export function blockedNote(reason: string | null | undefined): BlockedNote | null {
  if (!reason) return null;
  const [kind = "", key = ""] = reason.split(":", 2);
  if (kind.startsWith("dependency_") && key) {
    return {
      text: `Waiting on ${key}, which did not finish. Retry here retries ${key} first; this task starts after it.`,
      upstream: key,
    };
  }
  return { text: OWN_REASONS[reason] ?? reason.replace(/_/g, " "), upstream: null };
}
