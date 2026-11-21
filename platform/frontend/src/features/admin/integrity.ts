/** Reading the scheduled integrity checks' answers (see IntegrityPage). */
import type { Schemas } from "@/api/http";

export type IntegrityCheck = Schemas["IntegrityCheckOut"];

export const CHECKS: { kind: string; title: string; detail: string }[] = [
  {
    kind: "audit_chain",
    title: "Audit hash chains",
    detail:
      "Every audit chain recomputed: an entry edited, removed or inserted after it was written shows here.",
  },
  {
    kind: "audit_anchors",
    title: "Audit anchors",
    detail:
      "The chains checked against the heads anchored in the object store on the last days: a chain rewritten with its head shows here.",
  },
  {
    kind: "false_passes",
    title: "False-pass audit",
    detail: "Every gate or test pass of the last two days checked against its evidence.",
  },
];

function count(value: unknown): string {
  return typeof value === "number" ? value.toLocaleString() : "?";
}

/** The facts of a run worth reading at a glance, per kind; the raw summary otherwise. */
export function summaryFacts(check: IntegrityCheck): string[] {
  const s = check.summary;
  if (check.status === "error") {
    return [
      `The check could not run (${typeof s.error === "string" ? s.error : "unknown error"}).`,
    ];
  }
  if (check.kind === "audit_chain") {
    return [
      `${count(s.chains)} chains, ${count(s.entries)} entries (${count(s.anonymised)} anonymised)`,
      `${count(s.breaks)} breaks in ${count(s.broken_chains)} chains`,
    ];
  }
  if (check.kind === "audit_anchors") {
    const anchors = Array.isArray(s.anchors) ? (s.anchors as unknown[]).map(String) : [];
    return [
      anchors.length
        ? `Checked against the anchors of ${anchors.join(", ")}`
        : "No earlier anchor to check against yet",
      `${count(s.chains_checked)} chain heads compared, ${count(s.pruned)} pruned by retention, ${count(s.problems)} problems`,
      typeof s.written === "string"
        ? `Today's anchor written (${s.written})`
        : "Today's anchor already existed",
    ];
  }
  if (check.kind === "false_passes") {
    return [`${count(s.false_passes)} passes without their evidence`];
  }
  return Object.entries(s).map(([key, value]) => `${key}: ${JSON.stringify(value)}`);
}

/** The columns of a findings table: the keys the findings have, in first-seen order. */
export function findingColumns(findings: Record<string, unknown>[]): string[] {
  const seen: string[] = [];
  for (const finding of findings) {
    for (const key of Object.keys(finding)) if (!seen.includes(key)) seen.push(key);
  }
  return seen;
}

export function cell(value: unknown): string {
  if (value === null || value === undefined) return "";
  return typeof value === "string" ? value : JSON.stringify(value);
}
