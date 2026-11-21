/** Checkpoints, commits, compare/restore and exports (13 §2.16, §2.15 commits, §2.23). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { Operation } from "@/api/capabilities";
import type { Commit, Version, VersionCompare } from "@/api/contract";
import { newIdempotencyKey, projectPath, request, seg } from "@/api/request";
import { canRequest, useServed } from "@/features/files/served";
import { type ExportJobDetail, itemsOf, rebuildPending } from "@/features/versions/types";

export const VERSION_OPS = {
  list: "GET /api/v1/projects/{project_id}/versions",
  create: "POST /api/v1/projects/{project_id}/versions",
  compare: "GET /api/v1/projects/{project_id}/versions/compare",
  restore: "POST /api/v1/projects/{project_id}/versions/{version_id}/restore",
  commits: "GET /api/v1/projects/{project_id}/commits",
  exports: "GET /api/v1/projects/{project_id}/exports",
  createExport: "POST /api/v1/projects/{project_id}/exports",
  download: "GET /api/v1/projects/{project_id}/exports/{export_id}/download",
} as const satisfies Record<string, Operation>;

export const versionKeys = {
  list: (projectId: string) => ["project", projectId, "versions"] as const,
  commits: (projectId: string, ref: string) => ["project", projectId, "commits", ref] as const,
  compare: (projectId: string, from: string, to: string) =>
    ["project", projectId, "versions", "compare", from, to] as const,
  exports: (projectId: string) => ["project", projectId, "exports"] as const,
};

export function useVersions(projectId: string) {
  const served = useServed(VERSION_OPS.list);
  return {
    served,
    query: useQuery({
      queryKey: versionKeys.list(projectId),
      queryFn: async ({ signal }) =>
        (
          await request<{ items: Version[] }>("GET", projectPath(projectId, "/versions"), {
            query: { limit: 100 },
            signal,
          })
        ).items,
      enabled: canRequest(served) && projectId !== "",
    }),
  };
}

export function useCommits(projectId: string, ref: string) {
  const served = useServed(VERSION_OPS.commits);
  return {
    served,
    query: useQuery({
      queryKey: versionKeys.commits(projectId, ref),
      queryFn: async ({ signal }) =>
        itemsOf<Commit>(
          await request<unknown>("GET", projectPath(projectId, "/commits"), {
            query: { ref, limit: 100 },
            signal,
          }),
        ),
      enabled: canRequest(served),
    }),
  };
}

export function useCompareVersions(projectId: string, pair: { from: string; to: string } | null) {
  const served = useServed(VERSION_OPS.compare);
  return {
    served,
    query: useQuery({
      queryKey: versionKeys.compare(projectId, pair?.from ?? "", pair?.to ?? ""),
      queryFn: ({ signal }) =>
        request<VersionCompare>("GET", projectPath(projectId, "/versions/compare"), {
          query: { from: pair?.from, to: pair?.to },
          signal,
        }),
      enabled: canRequest(served) && pair !== null,
    }),
  };
}

export function useCreateCheckpoint(projectId: string) {
  const client = useQueryClient();
  const served = useServed(VERSION_OPS.create);
  return {
    served,
    mutation: useMutation({
      mutationFn: (body: { label: string; description: string | null }) =>
        request<Version>("POST", projectPath(projectId, "/versions"), { body }),
      onSettled: () => client.invalidateQueries({ queryKey: versionKeys.list(projectId) }),
    }),
  };
}

export function useRestoreVersion(projectId: string) {
  const client = useQueryClient();
  const served = useServed(VERSION_OPS.restore);
  return {
    served,
    mutation: useMutation({
      mutationFn: (versionId: string) =>
        request<unknown>("POST", projectPath(projectId, `/versions/${seg(versionId)}/restore`), {
          idempotencyKey: newIdempotencyKey(),
        }),
      onSettled: () =>
        Promise.all([
          client.invalidateQueries({ queryKey: versionKeys.list(projectId) }),
          client.invalidateQueries({ queryKey: ["project", projectId, "commits"] }),
          client.invalidateQueries({ queryKey: ["project", projectId, "files"] }),
        ]),
    }),
  };
}

const PENDING_EXPORT = new Set(["queued", "pending", "running", "building", "scanning"]);

export function isExportPending(status: string): boolean {
  return PENDING_EXPORT.has(status);
}

export function useExports(projectId: string) {
  const served = useServed(VERSION_OPS.exports);
  return {
    served,
    query: useQuery({
      queryKey: versionKeys.exports(projectId),
      queryFn: async ({ signal }) =>
        itemsOf<ExportJobDetail>(
          await request<unknown>("GET", projectPath(projectId, "/exports"), {
            query: { limit: 20 },
            signal,
          }),
        ),
      enabled: canRequest(served),
      // A job in progress, or a source ZIP whose rebuild check has not finished, is polled;
      // export.status_changed events also refresh the list.
      refetchInterval: (query) =>
        (query.state.data ?? []).some(
          (job) => isExportPending(job.status) || rebuildPending(job.rebuild),
        )
          ? 4000
          : false,
    }),
  };
}

export interface ExportOptions {
  includeContext: boolean;
  includeReports: boolean;
  includeTests: boolean;
  /** The delivery/ folder: the phase demo videos and screenshots and the readiness
   * report of the run that produced the version. */
  includeDelivery: boolean;
  /** A maintainer's override of a blocked export's findings (09 SC-44): the new export is of
   * that export's checkpoint and options, with the reviewed files. */
  override?: { exportId: string; justification: string };
}

export function useCreateExport(projectId: string) {
  const client = useQueryClient();
  const served = useServed(VERSION_OPS.createExport);
  return {
    served,
    mutation: useMutation({
      mutationFn: (options: ExportOptions) =>
        request<ExportJobDetail>("POST", projectPath(projectId, "/exports"), {
          idempotencyKey: newIdempotencyKey(),
          body: {
            kind: "source_zip",
            version_id: null,
            options: {
              include_ai_factory_context: options.includeContext,
              include_reports: options.includeReports,
              include_tests: options.includeTests,
              include_delivery: options.includeDelivery,
            },
            ...(options.override
              ? {
                  override: {
                    export_id: options.override.exportId,
                    justification: options.override.justification,
                  },
                }
              : {}),
          },
        }),
      onSettled: () => client.invalidateQueries({ queryKey: versionKeys.exports(projectId) }),
    }),
  };
}

/** The download endpoint answers 302 to a signed URL (valid ≤ 24 h). */
export function exportDownloadUrl(projectId: string, exportId: string): string {
  return projectPath(projectId, `/exports/${seg(exportId)}/download`);
}
