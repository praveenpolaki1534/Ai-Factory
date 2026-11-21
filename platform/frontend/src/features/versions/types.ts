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

/** One file the secret scan flagged: lines and rules, never the value (09 SC-44). */
export interface ScanFinding {
  path: string;
  rules: string[];
  /** `[line, rule]` of each match (the first 50; `count` says how many there are). */
  lines: [number, string][];
  count: number;
  /** The SHA-256 of the file's content, which an override names; empty on an older scan. */
  sha256: string;
  /** An issued credential (a private key, a provider's key or token): never exported. */
  hard: boolean;
  /** In a test suite, where credentials are usually fixtures. */
  test: boolean;
}

function finding(value: unknown): ScanFinding | null {
  if (!isRecord(value) || typeof value.path !== "string") return null;
  const lines = Array.isArray(value.lines)
    ? value.lines.flatMap((entry: unknown): [number, string][] =>
        Array.isArray(entry) && typeof entry[0] === "number" && typeof entry[1] === "string"
          ? [[entry[0], entry[1]]]
          : [],
      )
    : [];
  return {
    path: value.path,
    rules: Array.isArray(value.rules)
      ? value.rules.filter((r): r is string => typeof r === "string")
      : [],
    lines,
    count: typeof value.count === "number" ? value.count : lines.length,
    sha256: typeof value.sha256 === "string" ? value.sha256 : "",
    hard: value.hard === true,
    test: value.test === true,
  };
}

/** The scan's findings that block the export, or the ones a maintainer overrode. */
export function scanFindings(
  job: ExportJobDetail,
  which: "findings" | "overridden" = "findings",
): ScanFinding[] {
  const list = job.secret_scan?.[which];
  return Array.isArray(list) ? list.flatMap((f: unknown) => finding(f) ?? []) : [];
}

export function isBlocked(job: ExportJobDetail): boolean {
  return job.status === "failed" && job.error?.code === "export_blocked_secrets";
}

/** Blocked by an issued credential: no override (09 SC-44 point 3). */
export function isHardBlocked(job: ExportJobDetail): boolean {
  return (
    isBlocked(job) &&
    (job.secret_scan?.hard_block === true || scanFindings(job).some((f) => f.hard))
  );
}

/** Whether a maintainer can override the findings: none is an issued credential, and the scan
 * names each file by its content's hash (a scan from before overrides existed does not). */
export function isOverridable(job: ExportJobDetail): boolean {
  if (!isBlocked(job) || isHardBlocked(job)) return false;
  const findings = scanFindings(job);
  const counted = job.secret_scan?.findings_count;
  return (
    findings.length > 0 &&
    findings.every((f) => f.sha256 !== "") &&
    (typeof counted !== "number" || counted <= findings.length)
  );
}

const RULE_LABEL: Partial<Record<string, string>> = {
  credential_assignment: "password or key assigned",
  url_credentials: "user and password in a URL",
  jwt: "JWT",
  bearer_token: "bearer token",
  private_key: "private key",
  aws_access_key: "AWS access key",
  anthropic_key: "Anthropic API key",
  openai_key: "OpenAI API key",
  github_token: "GitHub token",
  slack_token: "Slack token",
  google_api_key: "Google API key",
  stripe_key: "Stripe live key",
};

/** What a scan rule found, in words. */
export function ruleLabel(rule: string): string {
  return RULE_LABEL[rule] ?? rule.replaceAll("_", " ");
}

/** Whether a source ZIP's rebuild check has not finished yet (the list keeps asking). */
export function rebuildPending(rebuild: ExportJobDetail["rebuild"]): boolean {
  return rebuild?.status === "queued" || rebuild?.status === "running";
}
