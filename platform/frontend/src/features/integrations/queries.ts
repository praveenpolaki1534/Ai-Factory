/**
 * Project-management integrations (17 §6, 13 §2.17b): an organization connects Jira Cloud, Azure
 * DevOps, Linear, Trello or GitHub Projects with a token that is sealed and never shown again; a
 * project binds one of their projects or boards, pulls its items as requirements, and builds
 * features from them while their status follows the run. Provider calls happen only in the
 * worker, so the page polls while a check or a pull is going on.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import type { Run } from "@/api/contract";
import { api, call, type Schemas } from "@/api/http";
import { newIdempotencyKey, projectPath, request } from "@/api/request";

export type Connection = Schemas["ConnectionOut"];
export type ConnectionRequest = Schemas["ConnectionIn"];
export type Binding = Schemas["BindingOut"];
export type ExternalItem = Schemas["ExternalItemOut"];
export type SyncEvent = Schemas["SyncEventOut"];
export type ProviderId = ConnectionRequest["provider"];
export type PlatformState = "planned" | "in_progress" | "in_review" | "done";

export const CONNECTIONS_OP = "GET /api/v1/orgs/{org_id}/integrations" satisfies Operation;
export const BINDING_OP = "GET /api/v1/projects/{project_id}/integration" satisfies Operation;

export interface ProviderInfo {
  id: ProviderId;
  label: string;
  /** The URL field, for providers with one per account. */
  url?: { label: string; placeholder: string };
  /** The user-name field, for providers that need one with the token. */
  username?: { label: string; placeholder: string };
  token: string;
}

export const PROVIDERS: ProviderInfo[] = [
  {
    id: "jira",
    label: "Jira Cloud",
    url: { label: "Site URL", placeholder: "https://your-site.atlassian.net" },
    username: { label: "Account e-mail", placeholder: "you@company.com" },
    token: "An API token from id.atlassian.com → Security → API tokens.",
  },
  {
    id: "jira_dc",
    label: "Jira Data Center",
    url: { label: "Jira base URL", placeholder: "https://jira.your-company.com" },
    token:
      "A personal access token (your profile → Personal Access Tokens). On a private network, " +
      "the platform's operator must allow private addresses.",
  },
  {
    id: "azure_devops",
    label: "Azure DevOps",
    url: {
      label: "Organization URL",
      placeholder: "https://dev.azure.com/your-organization (or a server's collection URL)",
    },
    token: "A personal access token with Work Items (read and write).",
  },
  {
    id: "linear",
    label: "Linear",
    token: "A personal API key from Linear → Settings → Security & access.",
  },
  {
    id: "trello",
    label: "Trello",
    username: { label: "API key", placeholder: "Your Power-Up's API key" },
    token: "A token generated for that API key.",
  },
  {
    id: "github_projects",
    label: "GitHub Projects",
    token: "A personal access token with the project and repo scopes.",
  },
];

/** Connected for design references (a project's Figma designs), never bound to work items. */
export const DESIGN_PROVIDERS: readonly string[] = ["figma"];

export function providerLabel(id: string): string {
  if (id === "figma") return "Figma";
  return PROVIDERS.find((p) => p.id === id)?.label ?? id;
}

export const PLATFORM_STATES: { id: PlatformState; label: string; detail: string }[] = [
  { id: "planned", label: "Planned", detail: "not used yet" },
  { id: "in_progress", label: "In progress", detail: "when a feature run starts" },
  { id: "in_review", label: "In review", detail: "when the run completes" },
  { id: "done", label: "Done", detail: "not used yet: you close the item after merging" },
];

const keys = {
  connections: (orgId: string) => ["org", orgId, "integrations"] as const,
  binding: (projectId: string) => ["project", projectId, "integration"] as const,
  items: (projectId: string) => ["project", projectId, "integration", "items"] as const,
  history: (projectId: string) => ["project", projectId, "integration", "history"] as const,
};

export function useConnections(orgId: string) {
  const available = useEndpoint(CONNECTIONS_OP);
  const query = useQuery({
    queryKey: keys.connections(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/integrations", {
          params: { path: { org_id: orgId } },
          signal,
        }),
      ),
    enabled: canTry(available) && orgId !== "",
    // The worker checks a new connection within seconds.
    refetchInterval: (q) =>
      (q.state.data?.items ?? []).some((c) => c.status === "checking") ? 3000 : false,
  });
  return { available, query };
}

export function useConnectionActions(orgId: string) {
  const client = useQueryClient();
  const refresh = () => void client.invalidateQueries({ queryKey: keys.connections(orgId) });
  const path = { params: { path: { org_id: orgId } } };
  return {
    create: useMutation({
      mutationFn: (body: ConnectionRequest) =>
        call(api.POST("/api/v1/orgs/{org_id}/integrations", { ...path, body })),
      onSuccess: refresh,
    }),
    check: useMutation({
      mutationFn: (connectionId: string) =>
        call(
          api.POST("/api/v1/orgs/{org_id}/integrations/{connection_id}/check", {
            params: { path: { org_id: orgId, connection_id: connectionId } },
          }),
        ),
      onSuccess: refresh,
    }),
    remove: useMutation({
      mutationFn: (connectionId: string) =>
        request<null>(
          "DELETE",
          `/api/v1/orgs/${encodeURIComponent(orgId)}/integrations/${encodeURIComponent(connectionId)}`,
        ),
      onSuccess: refresh,
    }),
  };
}

/** The project's binding, followed while its first pull has not happened yet. */
export function useBinding(projectId: string, pulling: boolean) {
  const available = useEndpoint(BINDING_OP);
  const query = useQuery({
    queryKey: keys.binding(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/integration", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: (q) =>
      pulling || (q.state.data?.bound && !q.state.data.last_pulled_at) ? 3000 : false,
  });
  return { available, query };
}

export function useItems(projectId: string, enabled: boolean, pulling: boolean) {
  return useQuery({
    queryKey: keys.items(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/integration/items", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: enabled && projectId !== "",
    refetchInterval: pulling ? 3000 : false,
  });
}

export function useHistory(projectId: string, enabled: boolean, pulling: boolean) {
  return useQuery({
    queryKey: keys.history(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/integration/history", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: enabled && projectId !== "",
    refetchInterval: pulling ? 3000 : false,
  });
}

export function useBindingActions(projectId: string) {
  const client = useQueryClient();
  const refresh = () =>
    void client.invalidateQueries({ queryKey: ["project", projectId, "integration"] });
  const path = { params: { path: { project_id: projectId } } };
  return {
    bind: useMutation({
      mutationFn: (body: Schemas["BindingIn"]) =>
        call(api.PUT("/api/v1/projects/{project_id}/integration", { ...path, body })),
      onSuccess: (binding) => {
        client.setQueryData(keys.binding(projectId), binding);
        refresh();
      },
    }),
    unbind: useMutation({
      mutationFn: () => request<null>("DELETE", projectPath(projectId, "/integration")),
      onSuccess: refresh,
    }),
    pull: useMutation({
      mutationFn: () =>
        call(api.POST("/api/v1/projects/{project_id}/integration/pull", { ...path })),
      onSuccess: refresh,
    }),
    build: useMutation({
      mutationFn: (items: ExternalItem[]) =>
        request<Run>("POST", projectPath(projectId, "/features"), {
          idempotencyKey: newIdempotencyKey(),
          body: {
            description: featureDescription(items),
            external_item_ids: items.map((i) => i.id),
            regression: { suites: ["unit"] },
          },
        }),
      onSuccess: () => {
        void client.invalidateQueries({ queryKey: ["project", projectId] });
      },
    }),
  };
}

/** What a feature built from pulled items asks for: their keys and titles, one per line. */
export function featureDescription(items: ExternalItem[]): string {
  const lines = items.map((i) => `- ${i.key}: ${i.title}`);
  return [`Build ${items.length === 1 ? "this item" : "these items"}:`, ...lines].join("\n");
}

// --- signing in with OAuth (E7) ---------------------------------------------------------------

export type SignInOption = Schemas["SignInOptionOut"];
export type SignIn = Schemas["IntegrationSignInOut"];
export const SIGN_IN_OP = "GET /api/v1/integrations/sign-in" satisfies Operation;

/** The tools this platform signs in to; the others take a token. */
export function useSignInOptions() {
  const available = useEndpoint(SIGN_IN_OP);
  return useQuery({
    queryKey: ["integrations", "sign-in"],
    queryFn: ({ signal }) => call(api.GET("/api/v1/integrations/sign-in", { signal })),
    enabled: canTry(available),
    staleTime: 5 * 60_000,
  });
}

export function useStartSignIn(orgId: string) {
  return useMutation({
    mutationFn: (body: Schemas["SignInIn"]) =>
      call(
        api.POST("/api/v1/orgs/{org_id}/integrations/oauth", {
          params: { path: { org_id: orgId } },
          body,
        }),
      ),
  });
}

/** Installing the GitHub App (E14): followed back from GitHub like a sign-in. */
export function useInstallGitHubApp(orgId: string) {
  return useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/integrations/github-app", {
          params: { path: { org_id: orgId } },
          body: {},
        }),
      ),
  });
}

/** A sign-in coming back from the tool, followed until the worker has exchanged its code. */
export function useSignIn(orgId: string, signInId: string | null) {
  const client = useQueryClient();
  return useQuery({
    // Not under the connections key: invalidating them must not refetch this query again.
    queryKey: ["integrations", "sign-in", orgId, signInId],
    queryFn: async ({ signal }) => {
      const found = await call(
        api.GET("/api/v1/orgs/{org_id}/integrations/oauth/{state_id}", {
          params: { path: { org_id: orgId, state_id: signInId ?? "" } },
          signal,
        }),
      );
      if (found.status === "connected") {
        void client.invalidateQueries({ queryKey: keys.connections(orgId) });
      }
      return found;
    },
    enabled: orgId !== "" && signInId !== null,
    refetchInterval: (q) =>
      q.state.data?.status === "connected" || q.state.data?.status === "failed" ? false : 2000,
  });
}

/** Go to the tool's consent page (a full navigation: the tool sends the person back). */
export function goTo(url: string): void {
  window.location.assign(url);
}

// --- sending the platform's stories to the tool (E8) -------------------------------------------

export type Exportable = Schemas["ExportableOut"];

/** Stories sent to the tool, and when (the list is followed for a minute at most). */
export interface Sent {
  ids: string[];
  at: number;
}

/** The project's stories the bound tool does not have yet; followed while sent ones are still
 * on it. Once they are gone, the items and the history are fetched again. */
export function useExportable(projectId: string, enabled: boolean, sent: Sent | null) {
  const client = useQueryClient();
  const waiting = (items: Exportable[] | undefined) =>
    sent !== null && (items ?? []).some((i) => sent.ids.includes(i.id));
  return useQuery({
    // Not under the items key: refreshing the items must not fetch this list again.
    queryKey: [...keys.binding(projectId), "exportable"],
    queryFn: async ({ signal }) => {
      const page = await call(
        api.GET("/api/v1/projects/{project_id}/integration/exportable", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      );
      if (sent !== null && !waiting(page.items)) {
        void client.invalidateQueries({ queryKey: keys.items(projectId), exact: true });
        void client.invalidateQueries({ queryKey: keys.history(projectId), exact: true });
      }
      return page;
    },
    enabled: enabled && projectId !== "",
    refetchInterval: (query) =>
      sent !== null && waiting(query.state.data?.items) && Date.now() - sent.at < 60_000
        ? 3000
        : false,
  });
}

export function useExport(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (requirementIds: string[]) =>
      call(
        api.POST("/api/v1/projects/{project_id}/integration/export", {
          params: { path: { project_id: projectId } },
          body: { requirement_ids: requirementIds },
        }),
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: keys.binding(projectId) });
    },
  });
}

// --- instant updates through webhooks (E9) -----------------------------------------------------

export type Webhook = Schemas["WebhookOut"];

export function useWebhookActions(projectId: string) {
  const client = useQueryClient();
  const refresh = () => void client.invalidateQueries({ queryKey: keys.binding(projectId) });
  return {
    create: useMutation({
      mutationFn: () =>
        call(
          api.POST("/api/v1/projects/{project_id}/integration/webhook", {
            params: { path: { project_id: projectId } },
          }),
        ),
      onSuccess: refresh,
    }),
    remove: useMutation({
      mutationFn: () => request<null>("DELETE", projectPath(projectId, "/integration/webhook")),
      onSuccess: refresh,
    }),
    register: useMutation({
      mutationFn: () =>
        call(
          api.POST("/api/v1/projects/{project_id}/integration/webhook/register", {
            params: { path: { project_id: projectId } },
          }),
        ),
      onSuccess: refresh,
    }),
  };
}

/** A registration asked for at ``at``, while the binding still says what it said before. */
export interface Registering {
  before: string | null;
  at: number;
}

/** The binding, followed while the worker registers its webhook in the tool (a minute at
 * most): until the registration time changes or an error comes back. */
export function useRegistration(projectId: string, asked: Registering | null) {
  return useQuery({
    queryKey: keys.binding(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/integration", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: asked !== null && projectId !== "",
    refetchInterval: (query) => {
      const binding = query.state.data;
      const failed = Boolean(binding?.webhook_error);
      const settled =
        failed || (binding?.webhook_registered_at ?? null) !== (asked?.before ?? null);
      return asked !== null && !settled && Date.now() - asked.at < 60_000 ? 2000 : false;
    },
  });
}

/** The tools whose webhook the platform registers itself (E12). */
export const REGISTERS_WEBHOOKS = new Set([
  "jira",
  "jira_dc",
  "azure_devops",
  "linear",
  "trello",
  "github_projects",
]);

/** Where each tool takes a webhook URL. */
export const WEBHOOK_HELP: Record<string, string> = {
  jira:
    "In Jira: Settings → System → WebHooks → Create a WebHook, with this URL and the issue " +
    "created, updated and deleted events (a Jira administrator).",
  jira_dc:
    "In Jira Data Center: Administration → System → WebHooks → Create a WebHook, with this URL " +
    "and the issue created, updated and deleted events.",
  azure_devops:
    "In Azure DevOps: Project settings → Service hooks → + → Web Hooks, once for Work item " +
    "created and once for Work item updated, with this URL.",
  linear:
    "In Linear: Settings → API → Webhooks → New webhook, with this URL and the Issues events " +
    "(a workspace administrator).",
  trello:
    "Trello takes webhooks through its API only: POST https://api.trello.com/1/webhooks with " +
    "this URL as callbackURL and the board's id as idModel.",
  github_projects:
    "On GitHub: the organization's Settings → Webhooks → Add webhook, with this URL, content " +
    "type application/json and the Projects v2 items event.",
};
