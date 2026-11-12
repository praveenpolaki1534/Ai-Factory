/** Organization routing policy, its versions and the side-effect-free simulator (13 §2.22, 06). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";

/** The GET response type (the generated component types `effort` as a 3-tuple; the path response as a list). */
export type RoutingPolicy = NonNullable<ReturnType<typeof useRoutingPolicy>["query"]["data"]>;
export type OrgRules = Schemas["OrgRules"];
export type TaskOverride = Schemas["TaskOverride"];
export type SimulateIn = Schemas["SimulateIn"];
export type SimulateOut = Schemas["SimulateOut"];
export type Model = Schemas["ModelOut"];
export type Tier = "t1_light" | "t2_balanced" | "t3_reasoning";
export type Effort = "low" | "medium" | "high" | "xhigh" | "max";

export const TIERS: readonly Tier[] = ["t1_light", "t2_balanced", "t3_reasoning"];
export const EFFORTS: readonly Effort[] = ["low", "medium", "high", "xhigh", "max"];
export const PROVIDERS = ["anthropic", "openai", "gemini", "openai_compatible"] as const;

export const routingKeys = {
  policy: (orgId: string) => ["org", orgId, "routing-policy"] as const,
  versions: (orgId: string) => ["org", orgId, "routing-policy", "versions"] as const,
  models: (orgId: string) => ["org", orgId, "routing-models"] as const,
};

export function useRoutingPolicy(orgId: string) {
  const available = useEndpoint("GET /api/v1/orgs/{org_id}/routing-policy");
  const query = useQuery({
    queryKey: routingKeys.policy(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/routing-policy", {
          params: { path: { org_id: orgId } },
          signal,
        }),
      ),
    enabled: canTry(available) && orgId !== "",
  });
  return { available, query };
}

/** History needs `org:manage_routing` (owners and admins). */
export function useRoutingVersions(orgId: string, enabled: boolean) {
  const available = useEndpoint("GET /api/v1/orgs/{org_id}/routing-policy/versions");
  const query = useQuery({
    queryKey: routingKeys.versions(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/routing-policy/versions", {
          params: { path: { org_id: orgId } },
          signal,
        }),
      ),
    enabled: enabled && canTry(available) && orgId !== "",
  });
  return { available, query };
}

export function useOrgModels(orgId: string) {
  return useQuery({
    queryKey: routingKeys.models(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/models", { params: { path: { org_id: orgId } }, signal }),
      ),
    enabled: orgId !== "",
  });
}

/**
 * Save the organization's rules. `If-Match: "rp-v<version>"` makes a concurrent edit fail with
 * 412 instead of silently overwriting it.
 */
export function useSaveRoutingPolicy(orgId: string) {
  const client = useQueryClient();
  const available = useEndpoint("PUT /api/v1/orgs/{org_id}/routing-policy");
  return {
    available,
    mutation: useMutation({
      mutationFn: ({ rules, version }: { rules: OrgRules; version: number }) =>
        call(
          api.PUT("/api/v1/orgs/{org_id}/routing-policy", {
            params: { path: { org_id: orgId }, header: { "if-match": `"rp-v${String(version)}"` } },
            body: { rules },
          }),
        ),
      onSuccess: (policy) => {
        client.setQueryData(routingKeys.policy(orgId), policy);
      },
      onSettled: () => client.invalidateQueries({ queryKey: routingKeys.versions(orgId) }),
    }),
  };
}

export function useSimulate(orgId: string) {
  const available = useEndpoint("POST /api/v1/orgs/{org_id}/routing-policy/simulate");
  return {
    available,
    mutation: useMutation({
      mutationFn: (body: SimulateIn) =>
        call(
          api.POST("/api/v1/orgs/{org_id}/routing-policy/simulate", {
            params: { path: { org_id: orgId } },
            body,
          }),
        ),
    }),
  };
}

/** Rules the editor starts from: the organization's own layer, with defaults made explicit. */
export function editableRules(rules: OrgRules): Required<OrgRules> {
  return {
    allowed_providers: rules.allowed_providers ?? null,
    disabled_models: rules.disabled_models ?? [],
    downgradable_task_types: rules.downgradable_task_types ?? null,
    local_only: rules.local_only ?? null,
    max_effort: rules.max_effort ?? null,
    task_overrides: rules.task_overrides ?? {},
    tier_models: rules.tier_models ?? {},
    zdr_required: rules.zdr_required ?? null,
  };
}

/** Drop empty overrides so saving does not record no-op entries. */
export function cleanRules(rules: Required<OrgRules>): OrgRules {
  const overrides: Record<string, TaskOverride> = {};
  for (const [task, o] of Object.entries(rules.task_overrides)) {
    if (o.tier || o.effort || o.pinned) overrides[task] = o;
  }
  const tiers: Record<string, string> = {};
  for (const [tier, model] of Object.entries(rules.tier_models)) {
    if (model) tiers[tier] = model;
  }
  return { ...rules, task_overrides: overrides, tier_models: tiers };
}
