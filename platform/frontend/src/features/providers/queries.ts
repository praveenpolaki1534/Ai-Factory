import { useQuery } from "@tanstack/react-query";

import { api, call } from "@/api/http";

export function providersKey(orgId: string) {
  return ["providers", orgId] as const;
}

/** The organization's model providers with their connection status. */
export function useProviders(orgId: string) {
  return useQuery({
    queryKey: providersKey(orgId),
    enabled: Boolean(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/models/providers", {
          params: { path: { org_id: orgId } },
          signal,
        }),
      ),
  });
}
