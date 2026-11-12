/** Architecture spec, its history and the module map (13 §2.14), typed from the backend schema. */
import { useQuery } from "@tanstack/react-query";

import type { Operation } from "@/api/capabilities";
import { api, ApiProblem, call, type Schemas } from "@/api/http";
import { useRefreshOn } from "@/features/execution/revisions";
import { canRequest, useServed } from "@/features/files/served";

export type Architecture = Schemas["ArchitectureOut"];
export type ArchitectureVersion = Schemas["ArchitectureVersionOut"];
export type Module = Schemas["ModuleOut"];

export const ARCH_OPS = {
  current: "GET /api/v1/projects/{project_id}/architecture",
  versions: "GET /api/v1/projects/{project_id}/architecture/versions",
  modules: "GET /api/v1/projects/{project_id}/modules",
} as const satisfies Record<string, Operation>;

function key(projectId: string) {
  return ["project", projectId, "architecture"] as const;
}

export function useArchitecture(projectId: string) {
  const served = useServed(ARCH_OPS.current);
  useRefreshOn("architecture", key(projectId));
  return {
    served,
    query: useQuery({
      queryKey: key(projectId),
      queryFn: ({ signal }) =>
        call(
          api.GET("/api/v1/projects/{project_id}/architecture", {
            params: { path: { project_id: projectId } },
            signal,
          }),
        ),
      enabled: canRequest(served) && projectId !== "",
      // 404 means "no architecture yet", which a retry will not change.
      retry: (count, error) => !(error instanceof ApiProblem && error.status === 404) && count < 2,
    }),
  };
}

export function useArchitectureVersions(projectId: string) {
  const served = useServed(ARCH_OPS.versions);
  return {
    served,
    query: useQuery({
      queryKey: [...key(projectId), "versions"],
      queryFn: async ({ signal }) =>
        (
          await call(
            api.GET("/api/v1/projects/{project_id}/architecture/versions", {
              params: { path: { project_id: projectId } },
              signal,
            }),
          )
        ).items,
      enabled: canRequest(served) && projectId !== "",
    }),
  };
}

export function useModules(projectId: string) {
  const served = useServed(ARCH_OPS.modules);
  return {
    served,
    query: useQuery({
      queryKey: ["project", projectId, "modules"],
      queryFn: async ({ signal }) =>
        (
          await call(
            api.GET("/api/v1/projects/{project_id}/modules", {
              params: { path: { project_id: projectId } },
              signal,
            }),
          )
        ).items,
      enabled: canRequest(served) && projectId !== "",
    }),
  };
}
