/** Projects and documents (13 §2.5, §2.7). */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, call, csrfHeaders, parseResponse, type Schemas } from "@/api/http";

export type Project = Schemas["ProjectOut"];
export type ProjectStatus = Project["status"];
export type DocumentItem = Schemas["DocumentOut"];
export type UploadItem = Schemas["UploadResult"]["items"][number];

const PAGE = 50;

export const projectKeys = {
  all: ["projects"] as const,
  list: (orgId: string, q: string) => ["projects", orgId, "list", q] as const,
  summary: (orgId: string) => ["projects", orgId, "summary"] as const,
  detail: (projectId: string) => ["project", projectId] as const,
  documents: (projectId: string) => ["project", projectId, "documents"] as const,
};

export function useProjectList(orgId: string, q: string) {
  return useInfiniteQuery({
    queryKey: projectKeys.list(orgId, q),
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      call(
        api.GET("/api/v1/projects", {
          params: {
            query: {
              org_id: orgId,
              limit: PAGE,
              ...(q ? { q } : {}),
              ...(pageParam ? { cursor: pageParam } : {}),
            },
          },
          signal,
        }),
      ),
    getNextPageParam: (page) => page.next_cursor ?? null,
  });
}

/** Up to 200 most recent projects, for the dashboard counts (exact below 200). */
export function useProjectSummary(orgId: string) {
  return useQuery({
    queryKey: projectKeys.summary(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects", {
          params: { query: { org_id: orgId, limit: 200, sort: "-last_activity_at" } },
          signal,
        }),
      ),
  });
}

export function useProject(projectId: string, enabled = true) {
  return useQuery({
    queryKey: projectKeys.detail(projectId),
    enabled: enabled && projectId !== "",
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
  });
}

export function useCreateProject() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["ProjectCreate"]) => call(api.POST("/api/v1/projects", { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: projectKeys.all }),
  });
}

export function useDocuments(projectId: string) {
  return useQuery({
    queryKey: projectKeys.documents(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/documents", {
          params: { path: { project_id: projectId }, query: { limit: 200 } },
          signal,
        }),
      ),
  });
}

/** Multipart upload; each file is accepted or rejected on its own (13 §2.7). */
export async function uploadDocuments(projectId: string, files: File[]): Promise<UploadItem[]> {
  const form = new FormData();
  for (const file of files) form.append("files", file, file.name);
  const response = await fetch(`/api/v1/projects/${encodeURIComponent(projectId)}/documents`, {
    method: "POST",
    body: form,
    credentials: "same-origin",
    headers: { Accept: "application/json", ...csrfHeaders("POST") },
  });
  const result = await parseResponse<Schemas["UploadResult"]>(response);
  return result.items;
}

export function useUploadDocuments(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (files: File[]) => uploadDocuments(projectId, files),
    onSettled: () => client.invalidateQueries({ queryKey: projectKeys.documents(projectId) }),
  });
}

export function useDeleteDocument(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (documentId: string) =>
      call(
        api.DELETE("/api/v1/projects/{project_id}/documents/{document_id}", {
          params: { path: { project_id: projectId, document_id: documentId } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: projectKeys.documents(projectId) }),
  });
}

export function isRejected(item: UploadItem): item is Schemas["RejectedUpload"] {
  return !("doc_kind" in item);
}

/**
 * Document status → badge. Statuses are `project_documents.status` (05 §4.2): uploaded →
 * validating → extracting → indexing → ingested, or failed / rejected. A stored file that has no
 * extractor yet (images, legacy Office) stays `uploaded` with `metadata.ingestion.reason`.
 */
export function documentTone(
  status: string,
  metadata: Record<string, unknown> = {},
): {
  tone: "ok" | "warn" | "fail" | "busy" | "idle";
  label: string;
} {
  switch (status) {
    case "uploaded": {
      const ingestion = metadata.ingestion;
      const waiting =
        typeof ingestion === "object" &&
        ingestion !== null &&
        "reason" in ingestion &&
        ingestion.reason === "needs_extractor";
      return waiting
        ? { tone: "idle", label: "Stored · no text extractor for this type yet" }
        : { tone: "busy", label: "Queued for ingestion" };
    }
    case "validating":
      return { tone: "busy", label: "Validating" };
    case "extracting":
      return { tone: "busy", label: "Extracting text" };
    case "indexing":
      return { tone: "busy", label: "Indexing" };
    case "ingested":
      return { tone: "ok", label: "Ingested" };
    case "failed":
      return { tone: "fail", label: "Failed" };
    case "rejected":
      return { tone: "fail", label: "Rejected" };
    default:
      return { tone: "idle", label: status };
  }
}

/** Whether ingestion can be queued again (`POST …/reprocess`; 409 while it runs). */
export function canReprocess(status: string): boolean {
  return status === "uploaded" || status === "ingested" || status === "failed";
}

export interface ScanSummary {
  verdict: "clean" | "warning" | "critical";
  criticalChunks: number;
  warningChunks: number;
  redactions: number;
  scannedAt: string | null;
}

/**
 * The document's prompt-injection scan (09 SC-38). The backend stores `{verdict, critical_chunks,
 * warning_chunks, redactions, scanned_at}`; 13's example shows `{verdict: "warnings",
 * findings_count}`, so both spellings are read (drift D13). Null until the document is scanned.
 */
export function scanSummary(scan: Record<string, unknown> | null | undefined): ScanSummary | null {
  if (!scan) return null;
  const raw = scan.verdict;
  const verdict =
    raw === "critical"
      ? "critical"
      : raw === "warning" || raw === "warnings"
        ? "warning"
        : raw === "clean"
          ? "clean"
          : null;
  if (!verdict) return null;
  const count = (key: string) => {
    const value = scan[key];
    return typeof value === "number" && Number.isFinite(value) ? value : 0;
  };
  return {
    verdict,
    criticalChunks: count("critical_chunks"),
    warningChunks: count("warning_chunks") || (verdict === "warning" ? count("findings_count") : 0),
    redactions: count("redactions"),
    scannedAt: typeof scan.scanned_at === "string" ? scan.scanned_at : null,
  };
}

const FINISHED: ReadonlySet<ProjectStatus> = new Set(["completed", "failed"]);

export function isActive(status: ProjectStatus): boolean {
  return !FINISHED.has(status);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${String(bytes)} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit] ?? "GB"}`;
}
