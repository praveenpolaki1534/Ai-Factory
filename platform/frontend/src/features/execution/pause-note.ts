import type { Run } from "@/api/contract";

export interface PauseNote {
  /** A few words for the run controls. */
  short: string;
  /** Why the run paused and what to do before resuming. */
  detail: string;
}

/** Why the platform paused a run, and what to do before resuming; `null` when a person paused
 * it. `summary.paused_limit.message` carries the provider's own words for `provider_quota`. */
export function pauseNote(run: Run): PauseNote | null {
  if (run.status !== "paused") return null;
  const limit = run.summary.paused_limit as { message?: unknown } | undefined;
  switch (run.paused_reason) {
    case "provider_quota": {
      const said = typeof limit?.message === "string" ? ` The provider said: ${limit.message}` : "";
      return {
        short: "AI provider usage limit reached",
        detail: `The AI provider account has no usage left. Raise its spend limit or add credits in the provider's console, then resume.${said}`,
      };
    }
    case "call_limit":
      return {
        short: "Model-call limit reached",
        detail:
          "The run made all the model calls it may. Raise max_llm_calls_per_run in the project settings, then resume.",
      };
    case "role_token_limit":
      return {
        short: "Agent token limit reached",
        detail:
          "An agent role used all its tokens for this run. Raise max_tokens_per_agent_role in the project settings, then resume.",
      };
    default:
      return null;
  }
}
