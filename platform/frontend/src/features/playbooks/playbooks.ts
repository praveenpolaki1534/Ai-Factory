/** Reading the organization playbooks API's answers (see PlaybooksPage). */
import type { Schemas } from "@/api/http";

type Playbook = Schemas["PlaybookOut"];
export type Verdict = "clean" | "warning" | "critical";

export interface Finding {
  severity: string;
  description: string;
  line: number | null;
  match: string;
}

export const MAX_CHARS = 8_000; // aifp.agents.org_playbooks.MAX_CHARS

/** An injection scan as the API stores it (`{verdict, findings}`: playbooks and plugins),
 * read defensively. */
export function scanOf(item: { scan: Record<string, unknown> }): {
  verdict: Verdict;
  findings: Finding[];
} {
  const scan = item.scan as { verdict?: unknown; findings?: unknown };
  const verdict =
    scan.verdict === "warning" || scan.verdict === "critical" ? scan.verdict : "clean";
  const findings = Array.isArray(scan.findings)
    ? (scan.findings as Partial<Finding>[]).map((f) => ({
        severity: f.severity ?? "",
        description: f.description ?? "",
        line: typeof f.line === "number" ? f.line : null,
        match: f.match ?? "",
      }))
    : [];
  return { verdict, findings };
}

/** Versions grouped by role and name, the newest version first in each group. */
export function groupPlaybooks(items: Playbook[]): { key: string; versions: Playbook[] }[] {
  const groups = new Map<string, Playbook[]>();
  for (const item of items) {
    const key = `${item.role} / ${item.name}`;
    groups.set(key, [...(groups.get(key) ?? []), item]);
  }
  return [...groups.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, versions]) => ({
      key,
      versions: [...versions].sort((a, b) => b.version - a.version),
    }));
}
