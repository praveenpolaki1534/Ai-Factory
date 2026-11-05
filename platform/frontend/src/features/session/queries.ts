/**
 * Session queries (13 §2.1). The session itself is an HttpOnly cookie; the browser only learns who
 * is signed in from GET /auth/me. A 401 there means "signed out", not an error.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, ApiProblem, call, isUnauthenticated, type Schemas } from "@/api/http";

export type Me = Schemas["MeOut"];
export type OrgWithRole = Schemas["OrgWithRole"];

export const ME_KEY = ["me"] as const;

export async function fetchMe(signal?: AbortSignal): Promise<Me | null> {
  try {
    return await call(api.GET("/api/v1/auth/me", { ...(signal ? { signal } : {}) }));
  } catch (error) {
    if (isUnauthenticated(error)) return null;
    throw error;
  }
}

export function useMe() {
  return useQuery({
    queryKey: ME_KEY,
    queryFn: ({ signal }) => fetchMe(signal),
    staleTime: 60_000,
    retry: (count, error) => !(error instanceof ApiProblem && error.status > 0) && count < 2,
  });
}

export function useLogin() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["LoginIn"]) => call(api.POST("/api/v1/auth/login", { body })),
    onSuccess: async () => {
      client.clear();
      await client.invalidateQueries({ queryKey: ME_KEY });
    },
  });
}

export function useRegister() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["RegisterIn"]) => call(api.POST("/api/v1/auth/register", { body })),
    onSuccess: async () => {
      client.clear();
      await client.invalidateQueries({ queryKey: ME_KEY });
    },
  });
}

export function useLogout() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => call(api.POST("/api/v1/auth/logout")),
    onSettled: () => {
      client.clear();
      client.setQueryData(ME_KEY, null);
    },
  });
}

export function canManage(role: OrgWithRole["role"] | undefined): boolean {
  return role === "owner" || role === "admin";
}

export function canCreateProjects(role: OrgWithRole["role"] | undefined): boolean {
  return role === "owner" || role === "admin" || role === "member";
}
