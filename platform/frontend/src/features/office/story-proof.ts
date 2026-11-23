import type { RunSummary, StoryProof } from "@/api/contract";

export interface StoryProofView {
  verified: number;
  failing: string[];
  notRun: string | null;
}

/**
 * The run's latest proof of its stories in a browser: the final checkpoint's when it ran them,
 * otherwise the last sprint checkpoint's that did. Null when no checkpoint ran story tests.
 */
export function storyProof(summary: RunSummary | undefined): StoryProofView | null {
  const states = summary?.checkpoints ?? {};
  const names = Object.keys(states).filter((name) => states[name]?.stories);
  if (names.length === 0) return null;
  const name = names.includes("final") ? "final" : names[names.length - 1];
  const proof: StoryProof = (name ? states[name]?.stories : undefined) ?? {};
  return {
    verified: proof.verified?.length ?? 0,
    failing: proof.failing ?? [],
    notRun: proof.not_run ?? null,
  };
}
