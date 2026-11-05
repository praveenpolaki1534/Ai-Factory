/** Architecture spec, its history and the module map (13 §2.14). */
import { useQuery } from "@tanstack/react-query";

import type { Operation } from "@/api/capabilities";
import type { Architecture, ModuleRow } from "@/api/contract";
import { ApiProblem, parseResponse } from "@/api/http";
import { projectPath, request } from "@/api/request";
import { canRequest, useServed } from "@/features/files/served";
import { itemsOf } from "@/features/versions/types";

export const ARCH_OPS = {
  current: "GET /api/v1/projects/{project_id}/architecture",
  versions: "GET /api/v1/projects/{project_id}/architecture/versions",
  modules: "GET /api/v1/projects/{project_id}/modules",
} as const satisfies Record<string, Operation>;

/** `markdown` inline, else a same-origin `markdown_url`; other origins are never fetched. */
async function withMarkdown(doc: Architecture, signal: AbortSignal): Promise<Architecture> {
  if (doc.markdown !== null || !doc.markdown_url?.startsWith("/")) return doc;
  const response = await fetch(doc.markdown_url, {
    credentials: "same-origin",
    headers: { Accept: "text/markdown, text/plain" },
    signal,
  });
  if (!response.ok) {
    await parseResponse<unknown>(response); // throws ApiProblem with the server's problem body
    throw new ApiProblem(response.status, null);
  }
  return { ...doc, markdown: await response.text() };
}

export function useArchitecture(projectId: string) {
  const served = useServed(ARCH_OPS.current);
  return {
    served,
    query: useQuery({
      queryKey: ["project", projectId, "architecture"],
      queryFn: async ({ signal }) =>
        withMarkdown(
          await request<Architecture>("GET", projectPath(projectId, "/architecture"), { signal }),
          signal,
        ),
      enabled: canRequest(served),
      retry: (count, error) => !(error instanceof ApiProblem && error.status === 404) && count < 2,
    }),
  };
}

export function useArchitectureVersions(projectId: string) {
  const served = useServed(ARCH_OPS.versions);
  return {
    served,
    query: useQuery({
      queryKey: ["project", projectId, "architecture", "versions"],
      queryFn: async ({ signal }) =>
        itemsOf<Architecture>(
          await request<unknown>("GET", projectPath(projectId, "/architecture/versions"), {
            signal,
          }),
        ),
      enabled: canRequest(served),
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
        itemsOf<ModuleRow>(
          await request<unknown>("GET", projectPath(projectId, "/modules"), { signal }),
        ),
      enabled: canRequest(served),
    }),
  };
}
