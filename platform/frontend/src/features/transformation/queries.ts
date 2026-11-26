/**
 * The transformation dossier (`aifp/api/v1/transformation.py`, docs 18 §6.2): what an imported
 * application is, what it could become, and what a person approved of it, before any migration
 * is built. A `transform` run writes it section by section; the page polls while it is written.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import type { Run } from "@/api/contract";
import { absolute, newIdempotencyKey, projectPath, request, seg } from "@/api/request";

export type Dossier = Schemas["DossierOut"];
export type DossierDetail = Schemas["DossierDetailOut"];
export type DossierSection = Schemas["DossierSectionOut"];
export type DossierItem = Schemas["DossierItemOut"];
export type Evidence = Schemas["DossierEvidenceOut"];
export type SectionInfo = Schemas["TransformationSectionOut"];
export type BusinessContext = Schemas["BusinessContext"];
export type ItemPatch = Schemas["DossierItemPatchIn"];
export type DossierDiff = Schemas["DossierDiffOut"];

export type Depth = "quick" | "standard" | "deep";
export type Decision = "proposed" | "approved" | "rejected" | "deferred";

export const TRANSFORMATION_OPS = {
  sections: "GET /api/v1/transformation/sections",
  start: "POST /api/v1/projects/{project_id}/transform",
  list: "GET /api/v1/projects/{project_id}/dossiers",
  detail: "GET /api/v1/projects/{project_id}/dossiers/{version}",
  patch: "PATCH /api/v1/projects/{project_id}/dossiers/{version}/items/{key}",
  regenerate: "POST /api/v1/projects/{project_id}/dossiers/{version}/regenerate",
  diff: "GET /api/v1/projects/{project_id}/dossiers/{before}/diff/{after}",
} as const satisfies Record<string, Operation>;

/** A section is written in seconds to a few minutes: poll while the dossier is a draft. */
export const DOSSIER_POLL_MS = 4000;

export const dossierKeys = {
  all: (projectId: string) => ["project", projectId, "dossiers"] as const,
  detail: (projectId: string, version: number) =>
    ["project", projectId, "dossiers", version] as const,
  diff: (projectId: string, before: number, after: number) =>
    ["project", projectId, "dossiers", "diff", before, after] as const,
};

/** What each depth writes, in the client's words (docs 18 §4.1). */
export const DEPTHS: readonly { value: Depth; label: string; detail: string }[] = [
  {
    value: "quick",
    label: "Quick",
    detail: "What the application does and how to migrate it: analysis, strategies, requirements.",
  },
  {
    value: "standard",
    label: "Standard",
    detail:
      "Adds research, process simplification, service and revenue opportunities, a roadmap and a prototype.",
  },
  {
    value: "deep",
    label: "Deep",
    detail: "The standard study with more research and a closer look at every module.",
  },
];

export function useSections() {
  const available = useEndpoint(TRANSFORMATION_OPS.sections);
  const query = useQuery({
    queryKey: ["transformation", "sections"],
    queryFn: ({ signal }) => call(api.GET("/api/v1/transformation/sections", { signal })),
    enabled: canTry(available),
    staleTime: Infinity,
  });
  return { available, query };
}

/** Whether a dossier is still being written (its run has sections left). */
export function isWriting(dossier: Pick<Dossier, "status" | "sections">): boolean {
  return dossier.status === "draft" && dossier.sections.some((s) => s.status !== "ready");
}

export function useDossiers(projectId: string) {
  const available = useEndpoint(TRANSFORMATION_OPS.list);
  const query = useQuery({
    queryKey: dossierKeys.all(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/dossiers", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: (q) => (q.state.data?.items.some(isWriting) ? DOSSIER_POLL_MS : false),
  });
  return { available, query };
}

export function useDossier(projectId: string, version: number | null) {
  return useQuery({
    queryKey: dossierKeys.detail(projectId, version ?? 0),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/dossiers/{version}", {
          params: { path: { project_id: projectId, version: version ?? 0 } },
          signal,
        }),
      ),
    enabled: projectId !== "" && version !== null,
    refetchInterval: (q) => (q.state.data && isWriting(q.state.data) ? DOSSIER_POLL_MS : false),
  });
}

export interface StartTransform {
  depth: Depth;
  context: BusinessContext;
}

export function useStartTransform(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: StartTransform) =>
      request<Run>("POST", projectPath(projectId, "/transform"), {
        idempotencyKey: newIdempotencyKey(),
        body,
      }),
    onSettled: () => client.invalidateQueries({ queryKey: ["project", projectId] }),
  });
}

export function usePatchItem(projectId: string, version: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ key, patch }: { key: string; patch: ItemPatch }) =>
      request<Schemas["DossierItemPatchOut"]>(
        "PATCH",
        projectPath(projectId, `/dossiers/${String(version)}/items/${seg(key)}`),
        { body: patch },
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: dossierKeys.all(projectId) }),
  });
}

export function useRegenerate(projectId: string, version: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (sections: string[] | null) =>
      request<Run>("POST", projectPath(projectId, `/dossiers/${String(version)}/regenerate`), {
        idempotencyKey: newIdempotencyKey(),
        body: sections ? { sections } : {},
      }),
    onSettled: () => client.invalidateQueries({ queryKey: ["project", projectId] }),
  });
}

export function useDossierDiff(projectId: string, before: number | null, after: number | null) {
  return useQuery({
    queryKey: dossierKeys.diff(projectId, before ?? 0, after ?? 0),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/dossiers/{before}/diff/{after}", {
          params: { path: { project_id: projectId, before: before ?? 0, after: after ?? 0 } },
          signal,
        }),
      ),
    enabled: projectId !== "" && before !== null && after !== null,
    staleTime: 30_000,
  });
}

/** Where the dossier downloads as one Markdown document. */
export function documentUrl(projectId: string, version: number): string {
  return absolute(projectPath(projectId, `/dossiers/${String(version)}/document`));
}

// --- what the page says about an item ---------------------------------------------------------

export const BASIS_LABEL: Record<string, string> = {
  code: "Verified in the code",
  runtime: "Verified on the running app",
  web: "Cited source",
  client: "Stated by the client",
  assumption: "Assumption",
};

export const CLASS_LABEL: Record<string, string> = {
  existing: "Existing",
  mandatory: "Needed for the migration",
  improvement: "Recommended improvement",
  future: "Optional future",
};

export const STATUS_LABEL: Record<string, string> = {
  proposed: "Proposed",
  approved: "Approved",
  rejected: "Rejected",
  deferred: "Deferred",
};

/** The figure fields of an item that have no cited source or client statement behind them. */
export function assumedFigures(item: DossierItem): string[] {
  const listed = item.data.assumed_figures;
  return Array.isArray(listed) ? listed.filter((v): v is string => typeof v === "string") : [];
}

export interface ReviewProgress {
  total: number;
  decided: number;
  approved: number;
  rejected: number;
  deferred: number;
  stale: number;
}

/** How far a person is through the items they decide on (questions are answered, not decided). */
export function reviewProgress(items: readonly DossierItem[]): ReviewProgress {
  const decidable = items.filter((i) => i.kind !== "question");
  const count = (status: string) => decidable.filter((i) => i.status === status).length;
  const approved = count("approved");
  const rejected = count("rejected");
  const deferred = count("deferred");
  return {
    total: decidable.length,
    decided: approved + rejected + deferred,
    approved,
    rejected,
    deferred,
    stale: items.filter((i) => i.stale).length,
  };
}
