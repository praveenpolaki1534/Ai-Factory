/**
 * Response shapes for file endpoints whose bodies 13 §2.15 describes in prose only. Parsers accept
 * the documented field names and the obvious alternatives, so the UI keeps working while the
 * backend settles on one.
 */
import type { SearchHit } from "@/api/contract";

export interface FileStatusItem {
  path: string;
  status: string;
  additions: number | null;
  deletions: number | null;
}

export interface FileStatusList {
  ref: string | null;
  baseRef: string | null;
  items: FileStatusItem[];
  truncated: boolean;
}

export interface SearchResults {
  items: SearchHit[];
  truncated: boolean;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function firstArray(body: Record<string, unknown>, keys: string[]): unknown[] {
  for (const key of keys) {
    const value = body[key];
    if (Array.isArray(value)) return value;
  }
  return [];
}

function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** Status from `status`, else from explorer `flags` (added / deleted / modified). */
function statusOf(item: Record<string, unknown>): string {
  if (typeof item.status === "string") return item.status;
  const flags = isRecord(item.flags) ? item.flags : {};
  if (flags.added === true) return "added";
  if (flags.deleted === true) return "deleted";
  if (flags.modified === true) return "modified";
  return "modified";
}

export function parseFileStatus(body: unknown): FileStatusList {
  if (!isRecord(body)) return { ref: null, baseRef: null, items: [], truncated: false };
  const items: FileStatusItem[] = [];
  for (const raw of firstArray(body, ["items", "entries", "files"])) {
    if (!isRecord(raw) || typeof raw.path !== "string") continue;
    items.push({
      path: raw.path,
      status: statusOf(raw),
      additions: numberOrNull(raw.additions),
      deletions: numberOrNull(raw.deletions),
    });
  }
  const base = body.base_ref ?? body.base;
  return {
    ref: typeof body.ref === "string" ? body.ref : null,
    baseRef: typeof base === "string" ? base : null,
    items,
    truncated: body.truncated === true,
  };
}

export function parseSearch(body: unknown): SearchResults {
  if (!isRecord(body)) return { items: [], truncated: false };
  const items: SearchHit[] = [];
  for (const raw of firstArray(body, ["items", "results", "hits"])) {
    if (!isRecord(raw) || typeof raw.path !== "string") continue;
    const line = numberOrNull(raw.line) ?? numberOrNull(raw.line_no);
    const preview =
      typeof raw.preview === "string"
        ? raw.preview
        : typeof raw.text === "string"
          ? raw.text
          : null;
    items.push({
      path: raw.path,
      ...(line === null ? {} : { line }),
      ...(preview === null ? {} : { preview }),
    });
  }
  return { items, truncated: body.truncated === true };
}
