/**
 * Log rows for the Terminal & Logs view: live `log.lines` events from the execution store plus
 * backfill from `GET /logs` (13 §2.19), merged, de-duplicated and sorted.
 *
 * Tabs are assigned deterministically from fields the API sends, never guessed from text:
 * - Agents: `source = agent`; Run: `source = run`.
 * - Sandbox lines go by sandbox kind (`GET /sandboxes`): `preview` → the preview service tab when
 *   the line names its service, else "Preview"; `gate` → "Tests & gates"; `task`, `import`,
 *   `analysis` → "Build & install", except lines of a testing task → "Tests & gates".
 * - Sandbox lines whose sandbox kind is unknown: testing role → "Tests & gates", else "Build & install".
 */
import type { LogEntry } from "@/features/execution/model";

export interface LogRow {
  key: string;
  ts: string;
  source: string;
  sandboxId: string | null;
  execId: string | null;
  stream: string;
  seq: number;
  text: string;
  taskId: string | null;
  role: string | null;
  service: string | null;
}

/** Item shape of `GET /logs` (13 §2.19); extra fields are optional because the API is still landing. */
export interface LogLineOut {
  id?: number;
  source: string;
  sandbox_id: string | null;
  exec_id: string | null;
  stream: string;
  seq: number;
  text: string;
  ts: string;
  task_id?: string | null;
  role?: string | null;
  service_name?: string | null;
}

export interface LogPage {
  items: LogLineOut[];
  next_after_id?: number | null;
}

export function fromEntry(entry: LogEntry): LogRow {
  return { ...entry, service: null };
}

export function fromLine(line: LogLineOut): LogRow {
  return {
    key: `api:${String(line.id ?? `${line.exec_id ?? ""}:${line.stream}:${String(line.seq)}`)}`,
    ts: line.ts,
    source: line.source,
    sandboxId: line.sandbox_id,
    execId: line.exec_id,
    stream: line.stream,
    seq: line.seq,
    text: line.text,
    taskId: line.task_id ?? null,
    role: line.role ?? null,
    service: line.service_name ?? null,
  };
}

/** One identity per emitted line, whichever path (event or backfill) delivered it. */
function identity(row: LogRow): string {
  if (row.execId) return `${row.execId}|${row.stream}|${String(row.seq)}`;
  return `${row.source}|${row.sandboxId ?? ""}|${row.stream}|${String(row.seq)}|${row.ts}|${row.text}`;
}

export function mergeRows(backfill: LogRow[], live: LogRow[]): LogRow[] {
  const seen = new Map<string, LogRow>();
  for (const row of backfill) seen.set(identity(row), row);
  for (const row of live) {
    const id = identity(row);
    const prior = seen.get(id);
    // Keep the richer row (the backfill may name the service; the event knows the role).
    seen.set(
      id,
      prior
        ? { ...prior, role: prior.role ?? row.role, service: prior.service ?? row.service }
        : row,
    );
  }
  return [...seen.values()].sort((a, b) => a.ts.localeCompare(b.ts) || a.seq - b.seq);
}

export type FixedTab = "all" | "agents" | "run" | "build" | "tests" | "preview";

export interface TabContext {
  /** sandbox id → kind (`task`, `gate`, `preview`, `analysis`, `import`). */
  sandboxKinds: ReadonlyMap<string, string>;
}

export function serviceTabId(service: string): string {
  return `service:${service}`;
}

export function tabsOf(row: LogRow, context: TabContext): string[] {
  const tabs = ["all"];
  if (row.source === "agent") {
    tabs.push("agents");
    return tabs;
  }
  if (row.source === "run") {
    tabs.push("run");
    return tabs;
  }
  const kind = row.sandboxId ? context.sandboxKinds.get(row.sandboxId) : undefined;
  if (kind === "preview") {
    tabs.push(row.service ? serviceTabId(row.service) : "preview");
  } else if (kind === "gate" || row.role === "testing") {
    tabs.push("tests");
  } else {
    tabs.push("build");
  }
  return tabs;
}

export interface LogFilter {
  tab: string;
  stream: "all" | "stdout" | "stderr";
  query: string;
}

export function filterRows(rows: LogRow[], filter: LogFilter, context: TabContext): LogRow[] {
  const query = filter.query.trim().toLowerCase();
  return rows.filter((row) => {
    if (filter.stream !== "all" && row.stream !== filter.stream) return false;
    if (query && !row.text.toLowerCase().includes(query)) return false;
    return filter.tab === "all" || tabsOf(row, context).includes(filter.tab);
  });
}

/** Lines as plain text for the clipboard: time, stream, text. */
export function rowsToText(rows: LogRow[]): string {
  return rows.map((r) => `${r.ts} [${r.stream}] ${r.text}`).join("\n");
}
