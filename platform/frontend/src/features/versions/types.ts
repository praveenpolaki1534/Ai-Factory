/** Shapes for versions, commits and exports beyond the shared contract (13 §2.16, §2.23). */
import type { ExportJob } from "@/api/contract";

/** The served export job: `secret_scan` and `error` hold paths and rule names, never values. */
export type ExportJobDetail = ExportJob;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** List bodies are `{items: [...]}` (13 §1.6); a bare array is accepted too. */
export function itemsOf<T>(body: unknown): T[] {
  if (Array.isArray(body)) return body as T[];
  if (isRecord(body) && Array.isArray(body.items)) return body.items as T[];
  return [];
}

/** `[backend_dev] Orders API` → role + title (08 §A15.2 agent commit messages). */
export function parseCommitMessage(message: string): { role: string | null; title: string } {
  const firstLine = message.split("\n")[0] ?? message;
  const match = /^\[([a-z][a-z0-9_]*)\]\s*(.*)$/.exec(firstLine);
  return match
    ? { role: match[1] ?? null, title: match[2] ?? firstLine }
    : { role: null, title: firstLine };
}

/** Paths a blocked export reported: `error.paths` and `secret_scan.findings[].path`. */
export function blockedPaths(job: ExportJobDetail): string[] {
  const strings = (value: unknown) =>
    Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
  const findings = job.secret_scan?.findings;
  const fromScan = Array.isArray(findings)
    ? findings.map((f: unknown) => (isRecord(f) ? f.path : null))
    : [];
  return [...new Set([...strings(job.error?.paths), ...strings(fromScan)])];
}
