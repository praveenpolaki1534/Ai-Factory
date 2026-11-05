/** Files, search, diffs and explorer status (13 §2.15). All spec endpoints, gated by the catalog. */
import { queryOptions, useQuery } from "@tanstack/react-query";

import type { Operation } from "@/api/capabilities";
import type { Diff, FileContent, FileTree } from "@/api/contract";
import { buildPath, projectPath, request } from "@/api/request";
import { canRequest, type Served } from "@/features/files/served";
import { parseFileStatus, parseSearch } from "@/features/files/types";

export const FILE_OPS = {
  tree: "GET /api/v1/projects/{project_id}/files",
  content: "GET /api/v1/projects/{project_id}/files/content",
  search: "GET /api/v1/projects/{project_id}/files/search",
  diff: "GET /api/v1/projects/{project_id}/files/diff",
  status: "GET /api/v1/projects/{project_id}/files/status",
} as const satisfies Record<string, Operation>;

export const fileKeys = {
  tree: (projectId: string, ref: string, path: string) =>
    ["project", projectId, "files", "tree", ref, path] as const,
  content: (projectId: string, ref: string, path: string) =>
    ["project", projectId, "files", "content", ref, path] as const,
  search: (projectId: string, ref: string, q: string, mode: string) =>
    ["project", projectId, "files", "search", ref, mode, q] as const,
  diff: (projectId: string, from: string, to: string, path: string | null) =>
    ["project", projectId, "files", "diff", from, to, path] as const,
  status: (projectId: string, ref: string) =>
    ["project", projectId, "files", "status", ref] as const,
};

export function treeQuery(projectId: string, ref: string, path: string, served: Served) {
  return queryOptions({
    queryKey: fileKeys.tree(projectId, ref, path),
    queryFn: ({ signal }) =>
      request<FileTree>("GET", projectPath(projectId, "/files"), {
        query: { ref, path, depth: 1 },
        signal,
      }),
    enabled: canRequest(served),
    staleTime: 30_000,
  });
}

export function useFileContent(
  projectId: string,
  ref: string,
  path: string | null,
  served: Served,
) {
  return useQuery({
    queryKey: fileKeys.content(projectId, ref, path ?? ""),
    queryFn: ({ signal }) =>
      request<FileContent>("GET", projectPath(projectId, "/files/content"), {
        query: { path, ref },
        signal,
      }),
    enabled: canRequest(served) && path !== null,
    staleTime: 15_000,
  });
}

export type SearchMode = "text" | "path";

export function useFileSearch(
  projectId: string,
  ref: string,
  q: string,
  mode: SearchMode,
  served: Served,
) {
  return useQuery({
    queryKey: fileKeys.search(projectId, ref, q, mode),
    queryFn: async ({ signal }) =>
      parseSearch(
        await request<unknown>("GET", projectPath(projectId, "/files/search"), {
          query: { q, mode, ref, limit: 200 },
          signal,
        }),
      ),
    enabled: canRequest(served) && q.trim().length >= 2,
  });
}

export interface DiffRequest {
  from: string;
  to: string;
  path: string | null;
}

export function useFileDiff(projectId: string, diff: DiffRequest | null, served: Served) {
  return useQuery({
    queryKey: fileKeys.diff(projectId, diff?.from ?? "", diff?.to ?? "", diff?.path ?? null),
    queryFn: ({ signal }) =>
      request<Diff>("GET", projectPath(projectId, "/files/diff"), {
        query: {
          from: diff?.from,
          to: diff?.to,
          path: diff?.path,
          format: "structured",
          context: 3,
        },
        signal,
      }),
    enabled: canRequest(served) && diff !== null,
  });
}

export function useFileStatus(projectId: string, ref: string, served: Served) {
  return useQuery({
    queryKey: fileKeys.status(projectId, ref),
    queryFn: async ({ signal }) =>
      parseFileStatus(
        await request<unknown>("GET", projectPath(projectId, "/files/status"), {
          query: { ref },
          signal,
        }),
      ),
    enabled: canRequest(served),
    staleTime: 15_000,
  });
}

/** Raw bytes as an attachment (13 §2.15); never rendered inline on the app domain. */
export function rawFileUrl(projectId: string, path: string, ref: string): string {
  return buildPath(projectPath(projectId, "/files/raw"), { path, ref });
}
