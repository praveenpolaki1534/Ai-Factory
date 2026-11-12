/** Shapes for versions, commits and exports beyond the shared contract (13 §2.16, §2.23). */
import type { ExportJob } from "@/api/contract";

export interface CompareFile {
  path: string;
  status: string;
  additions: number | null;
  deletions: number | null;
}

export interface VersionCompare {
  from: { ref: string; commit_sha: string | null };
  to: { ref: string; commit_sha: string | null };
  stats: { files_changed: number; insertions: number; deletions: number };
  files: CompareFile[];
  truncated: boolean;
}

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

export function parseCompare(body: unknown): VersionCompare {
  const record = isRecord(body) ? body : {};
  const side = (value: unknown) => {
    const r = isRecord(value) ? value : {};
    return {
      ref: typeof r.ref === "string" ? r.ref : "",
      commit_sha: typeof r.commit_sha === "string" ? r.commit_sha : null,
    };
  };
  const stats = isRecord(record.stats) ? record.stats : {};
  const num = (value: unknown) => (typeof value === "number" ? value : 0);
  const files: CompareFile[] = [];
  const list = Array.isArray(record.files)
    ? record.files
    : Array.isArray(record.changed_files)
      ? record.changed_files
      : [];
  for (const raw of list) {
    if (typeof raw === "string")
      files.push({ path: raw, status: "modified", additions: null, deletions: null });
    else if (isRecord(raw) && typeof raw.path === "string") {
      files.push({
        path: raw.path,
        status: typeof raw.status === "string" ? raw.status : "modified",
        additions: typeof raw.additions === "number" ? raw.additions : null,
        deletions: typeof raw.deletions === "number" ? raw.deletions : null,
      });
    }
  }
  return {
    from: side(record.from),
    to: side(record.to),
    stats: {
      files_changed: num(stats.files_changed) || files.length,
      insertions: num(stats.insertions),
      deletions: num(stats.deletions),
    },
    files,
    truncated: record.truncated === true,
  };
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
