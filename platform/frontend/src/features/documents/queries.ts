/** One document: its chunks, injection-scan findings, quarantine releases and reprocessing (13 §2.7). */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import { useRefreshOn } from "@/features/execution/revisions";
import { projectKeys } from "@/features/projects/queries";

export type Chunk = Schemas["ChunkOut"];
export type DocumentDetail = Schemas["DocumentOut"];

const CHUNK_PAGE = 50;

export const documentKeys = {
  detail: (projectId: string, documentId: string) =>
    [...projectKeys.documents(projectId), documentId] as const,
  chunks: (projectId: string, documentId: string, quarantinedOnly: boolean) =>
    [...projectKeys.documents(projectId), documentId, "chunks", quarantinedOnly] as const,
};

export function useDocument(projectId: string, documentId: string) {
  // Prefix of every documents key: ingestion and release events refresh the list, this document
  // and its chunks.
  useRefreshOn("documents", projectKeys.documents(projectId));
  return useQuery({
    queryKey: documentKeys.detail(projectId, documentId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/documents/{document_id}", {
          params: { path: { project_id: projectId, document_id: documentId } },
          signal,
        }),
      ),
    enabled: projectId !== "" && documentId !== "",
  });
}

/** Chunks in reading order; `cursor` is the last ordinal of the previous page. */
export function useChunks(projectId: string, documentId: string, quarantinedOnly: boolean) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/documents/{document_id}/chunks");
  const query = useInfiniteQuery({
    queryKey: documentKeys.chunks(projectId, documentId, quarantinedOnly),
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/documents/{document_id}/chunks", {
          params: {
            path: { project_id: projectId, document_id: documentId },
            query: {
              limit: CHUNK_PAGE,
              ...(quarantinedOnly ? { quarantined: true } : {}),
              ...(pageParam ? { cursor: pageParam } : {}),
            },
          },
          signal,
        }),
      ),
    getNextPageParam: (page) => page.next_cursor ?? null,
    enabled: canTry(available) && projectId !== "" && documentId !== "",
  });
  return { available, query };
}

/** Maintainers release a quarantined chunk to agents with a reason (09 SC-38). */
export function useReleaseChunk(projectId: string, documentId: string) {
  const client = useQueryClient();
  const available = useEndpoint(
    "POST /api/v1/projects/{project_id}/documents/{document_id}/chunks/{chunk_id}/release",
  );
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ chunkId, note }: { chunkId: string; note: string }) =>
        call(
          api.POST(
            "/api/v1/projects/{project_id}/documents/{document_id}/chunks/{chunk_id}/release",
            {
              params: {
                path: { project_id: projectId, document_id: documentId, chunk_id: chunkId },
              },
              body: { note },
            },
          ),
        ),
      onSettled: () =>
        client.invalidateQueries({ queryKey: documentKeys.detail(projectId, documentId) }),
    }),
  };
}

/** Queue ingestion again (`202`); `409` while the document is being processed. */
export function useReprocess(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint(
    "POST /api/v1/projects/{project_id}/documents/{document_id}/reprocess",
  );
  return {
    available,
    mutation: useMutation({
      mutationFn: (documentId: string) =>
        call(
          api.POST("/api/v1/projects/{project_id}/documents/{document_id}/reprocess", {
            params: { path: { project_id: projectId, document_id: documentId } },
          }),
        ),
      onSettled: () => client.invalidateQueries({ queryKey: projectKeys.documents(projectId) }),
    }),
  };
}

/** `302` to a short-lived signed URL with `Content-Disposition: attachment` (audited). */
export function documentDownloadUrl(projectId: string, documentId: string): string {
  return `/api/v1/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(documentId)}/download`;
}

export function documentUrl(projectId: string, documentId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(documentId)}`;
}

export interface Finding {
  severity: "critical" | "warning";
  description: string;
  line: number | null;
  match: string | null;
}

/** `scan_findings` entries: `{severity: "CRITICAL" | "WARNING", description, line, match}`. */
export function findingsOf(chunk: Pick<Chunk, "scan_findings">): Finding[] {
  return chunk.scan_findings.map((f) => ({
    severity: String(f.severity).toLowerCase() === "critical" ? "critical" : "warning",
    description: typeof f.description === "string" ? f.description : "Suspicious instruction",
    line: typeof f.line === "number" ? f.line : null,
    match: typeof f.match === "string" ? f.match : null,
  }));
}
