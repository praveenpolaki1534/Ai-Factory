/**
 * Organization plugins (FR-PLG-03/04, 13 §2.2b; backend P10 slices 4-8): custom tools an
 * organization offers its agents, by manifest. A manifest declares HTTP tools (an https endpoint
 * each) and/or a remote MCP server whose tools are discovered when it is installed.
 *
 * Installing validates the manifest, checks every endpoint against the platform's outbound rules
 * and scans every text a model would read for prompt injection: a critical finding blocks the
 * version for good, warnings must be acknowledged before it is activated. The endpoint token is
 * sealed and never shown again. Owners and admins install and activate; everyone reads.
 *
 * The page is a directory of everything agents are connected to: each plugin is a card that opens
 * its versions in a side panel, and the organization's model providers are listed beside them
 * (they are managed on their own page).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, FileCode2, Plug, Power, PowerOff, Search } from "lucide-react";
import { type SubmitEvent, useMemo, useState } from "react";
import { Link } from "react-router";

import { useEndpoints } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import { EndpointGate } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Field, Input, Textarea } from "@/components/ui/field";
import { SidePanel } from "@/components/ui/side-panel";
import { scanOf, type Verdict } from "@/features/playbooks/playbooks";
import { ConnectWizard } from "@/features/plugins/ConnectWizard";
import {
  currentVersion,
  groupPlugins,
  mcpServerOf,
  parseManifest,
  type PluginGroup,
  tileOf,
} from "@/features/plugins/plugins";
import { ConnectionBadge } from "@/features/providers/ProvidersPage";
import { useProviders } from "@/features/providers/queries";
import { useSession } from "@/features/session/org-context";
import { canManage } from "@/features/session/queries";
import { cn } from "@/lib/utils";

type Plugin = Schemas["PluginOut"];

const STATUS_TONE: Record<Plugin["status"], Tone> = {
  active: "ok",
  scanned: "idle",
  blocked: "fail",
  retired: "idle",
};

const VERDICT_TONE: Record<Verdict, Tone> = { clean: "ok", warning: "warn", critical: "fail" };

/** What a card says about its plugin, in the words of someone deciding what to do next. */
function cardStatus(plugin: Plugin): { tone: Tone; label: string } {
  if (plugin.status === "active") return { tone: "ok", label: "In use" };
  if (plugin.status === "blocked") return { tone: "fail", label: "Blocked" };
  if (plugin.status === "retired") return { tone: "idle", label: "Retired" };
  return scanOf(plugin).verdict === "warning"
    ? { tone: "warn", label: "Has warnings" }
    : { tone: "idle", label: "Not switched on" };
}

type Filter = "all" | "active" | "waiting" | "blocked";

const FILTERS: { value: Filter; label: string; match: (plugin: Plugin) => boolean }[] = [
  { value: "all", label: "All", match: () => true },
  { value: "active", label: "In use", match: (p) => p.status === "active" },
  { value: "waiting", label: "Not switched on", match: (p) => p.status === "scanned" },
  { value: "blocked", label: "Blocked", match: (p) => p.status === "blocked" },
];

export function PluginsPage() {
  return (
    <div className="max-w-5xl space-y-10">
      <EndpointGate
        operation="GET /api/v1/orgs/{org_id}/plugins"
        feature="Organization plugins"
        phase="P10"
      >
        <Plugins />
      </EndpointGate>
      <ModelProviders />
    </div>
  );
}

function Tile({ name, className }: { name: string; className?: string }) {
  const { initials, hue } = tileOf(name);
  const ink = `hsl(${String(hue)} 70% 48%)`;
  return (
    <span
      aria-hidden="true"
      className={cn(
        "flex size-11 shrink-0 items-center justify-center rounded-lg text-sm font-semibold",
        className,
      )}
      style={{
        backgroundColor: `color-mix(in srgb, ${ink} 16%, var(--card))`,
        color: `color-mix(in srgb, ${ink} 65%, var(--foreground))`,
      }}
    >
      {initials}
    </span>
  );
}

const card =
  "group flex w-full items-center gap-3.5 rounded-xl border border-border bg-card p-4 text-left transition-colors hover:border-accent";

function Plugins() {
  const { org } = useSession();
  const orgId = org?.id ?? "";
  const manager = canManage(org?.role);
  const client = useQueryClient();
  const key = ["plugins", orgId] as const;
  const plugins = useQuery({
    queryKey: key,
    enabled: Boolean(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/plugins", { params: { path: { org_id: orgId } }, signal }),
      ),
  });
  const refresh = () => client.invalidateQueries({ queryKey: key });
  const groups = useMemo(() => groupPlugins(plugins.data?.items ?? []), [plugins.data]);

  const [adding, setAdding] = useState(false);
  const [connecting, setConnecting] = useState(false);
  // The connect wizard needs the API's look at a server before installing (P10 slice 26).
  const served = useEndpoints({ discover: "POST /api/v1/orgs/{org_id}/plugins/discover" });
  const canConnect = served.discover !== "missing";
  const [opened, setOpened] = useState<string | null>(null);
  const [installed, setInstalled] = useState<Plugin | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");

  const needle = query.trim().toLowerCase();
  const match = FILTERS.find((f) => f.value === filter)?.match ?? (() => true);
  const shown = groups.filter((group) => {
    const current = currentVersion(group);
    if (!match(current)) return false;
    if (!needle) return true;
    return [group.name, ...current.tools, ...current.hosts].some((text) =>
      text.toLowerCase().includes(needle),
    );
  });
  const openGroup = groups.find((group) => group.name === opened);

  return (
    <section className="space-y-5" aria-labelledby="plugins-title">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 id="plugins-title" className="text-2xl font-semibold md:text-[1.75rem]">
            Plugins and integrations
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            Tools your organization offers its agents: your own HTTP endpoints or a remote MCP
            server. Agents’ tool input goes to the endpoints you name; every answer comes back
            scanned and marked as outside data.
          </p>
        </div>
        {manager ? (
          <div className="flex flex-wrap gap-2">
            <Button
              variant={canConnect ? "outline" : "default"}
              onClick={() => {
                setAdding(true);
              }}
            >
              <FileCode2 aria-hidden="true" className="size-4" />
              Paste a manifest
            </Button>
            {canConnect ? (
              <Button
                onClick={() => {
                  setConnecting(true);
                }}
              >
                <Plug aria-hidden="true" className="size-4" />
                Connect a server
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>

      {groups.length > 0 ? (
        <div className="flex flex-wrap items-center gap-3">
          <div
            role="radiogroup"
            aria-label="Show"
            className="flex rounded-lg border border-border bg-card p-0.5"
          >
            {FILTERS.map(({ value, label, match: counts }) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={filter === value}
                className={cn(
                  "rounded-md px-3 py-1.5 text-sm text-muted-foreground hover:text-foreground",
                  filter === value && "bg-accent-soft font-medium text-foreground",
                )}
                onClick={() => {
                  setFilter(value);
                }}
              >
                {label}{" "}
                <span className="tabular text-muted-foreground">
                  {groups.filter((group) => counts(currentVersion(group))).length}
                </span>
              </button>
            ))}
          </div>
          <div className="relative min-w-48 flex-1 sm:max-w-xs">
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
            />
            <Input
              type="search"
              aria-label="Find a plugin"
              placeholder="Find by name, tool or host"
              className="bg-card pl-9"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
              }}
            />
          </div>
        </div>
      ) : null}

      {plugins.isPending ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Skeleton className="h-20" />
          <Skeleton className="h-20" />
        </div>
      ) : plugins.isError ? (
        <ProblemAlert error={plugins.error} onRetry={() => void plugins.refetch()} />
      ) : groups.length === 0 ? (
        <EmptyState
          title="No plugins yet"
          action={
            manager ? (
              <Button
                variant="outline"
                onClick={() => {
                  if (canConnect) setConnecting(true);
                  else setAdding(true);
                }}
              >
                {canConnect ? "Connect the first one" : "Add the first one"}
              </Button>
            ) : undefined
          }
        >
          {manager
            ? "A plugin gives agents tools of your own, such as looking up a ticket or a customer: connect an MCP server such as GitHub, Linear or Notion, or paste a manifest."
            : "An owner or admin of the organization can add one."}
        </EmptyState>
      ) : shown.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
          No plugin matches. Clear the search or show all.
        </p>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2" aria-label="Plugins">
          {shown.map((group) => (
            <li key={group.name}>
              <PluginCard
                group={group}
                onOpen={() => {
                  setOpened(group.name);
                }}
              />
            </li>
          ))}
        </ul>
      )}

      {adding ? (
        <SidePanel
          title="Add a plugin"
          description="Nothing reaches agents until you switch a version on."
          onClose={() => {
            setAdding(false);
          }}
        >
          <InstallForm
            orgId={orgId}
            onInstalled={async (plugin) => {
              await refresh();
              setInstalled(plugin);
              setOpened(plugin.name);
              setAdding(false);
            }}
          />
        </SidePanel>
      ) : null}

      {connecting ? (
        <ConnectWizard
          orgId={orgId}
          onClose={() => {
            setConnecting(false);
          }}
          onInstalled={refresh}
        />
      ) : null}

      {openGroup && !adding && !connecting ? (
        <SidePanel
          title={
            <span className="flex items-center gap-3">
              <Tile name={openGroup.name} className="size-9 text-xs" />
              <span className="truncate font-mono text-base">{openGroup.name}</span>
            </span>
          }
          description={describe(currentVersion(openGroup))}
          onClose={() => {
            setOpened(null);
            setInstalled(null);
          }}
        >
          {installed?.name === openGroup.name ? (
            <p
              role="status"
              className="mb-4 rounded-md border border-border bg-muted/60 p-3 text-sm"
            >
              Installed {installed.name} v{installed.version} with {installed.tools.length} tool
              {installed.tools.length === 1 ? "" : "s"}:{" "}
              {installed.status === "blocked"
                ? "blocked by the injection check. It can never be activated."
                : scanOf(installed).verdict === "warning"
                  ? "it has warnings to read before you activate it."
                  : "the check found nothing. Activate it below when ready."}
            </p>
          ) : null}
          <h3 className="mb-2 text-sm font-semibold">Versions</h3>
          <ul className="divide-y divide-border rounded-lg border border-border">
            {openGroup.versions.map((plugin) => (
              <VersionRow
                key={plugin.id}
                plugin={plugin}
                orgId={orgId}
                manager={manager}
                onChanged={refresh}
              />
            ))}
          </ul>
        </SidePanel>
      ) : null}
    </section>
  );
}

/** One line on what a plugin is: how it is reached and how much it offers. */
function describe(plugin: Plugin): string {
  const kind = mcpServerOf(plugin) ? "MCP server" : "HTTP tools";
  const tools = `${String(plugin.tools.length)} tool${plugin.tools.length === 1 ? "" : "s"}`;
  const host = plugin.hosts[0];
  const more = plugin.hosts.length > 1 ? ` and ${String(plugin.hosts.length - 1)} more` : "";
  return host ? `${kind}, ${tools}, at ${host}${more}` : `${kind}, ${tools}`;
}

function PluginCard({ group, onOpen }: { group: PluginGroup; onOpen: () => void }) {
  const current = currentVersion(group);
  const status = cardStatus(current);
  return (
    <button type="button" className={card} onClick={onOpen} aria-label={`Open ${group.name}`}>
      <Tile name={group.name} />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="truncate font-medium">{group.name}</span>
          <span className="shrink-0 text-xs text-muted-foreground">v{current.version}</span>
          <span className="ml-auto shrink-0">
            <StatusBadge tone={status.tone} label={status.label} />
          </span>
        </span>
        <span className="mt-0.5 block truncate text-sm text-muted-foreground">
          {describe(current)}
        </span>
      </span>
      <ChevronRight
        aria-hidden="true"
        className="size-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5"
      />
    </button>
  );
}

function VersionRow({
  plugin,
  orgId,
  manager,
  onChanged,
}: {
  plugin: Plugin;
  orgId: string;
  manager: boolean;
  onChanged: () => Promise<void>;
}) {
  const { verdict, findings } = scanOf(plugin);
  const server = mcpServerOf(plugin);
  const [acknowledged, setAcknowledged] = useState(false);
  const path = { org_id: orgId, plugin_id: plugin.id };
  const activate = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/plugins/{plugin_id}/activate", {
          params: { path },
          body: { acknowledge_warnings: acknowledged },
        }),
      ),
    onSettled: onChanged,
  });
  const retire = useMutation({
    mutationFn: () =>
      call(api.POST("/api/v1/orgs/{org_id}/plugins/{plugin_id}/retire", { params: { path } })),
    onSettled: onChanged,
  });
  const label = `version ${String(plugin.version)}`;
  return (
    <li className="space-y-3 px-4 py-4 text-sm" aria-label={`${plugin.name} ${label}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">v{plugin.version}</span>
        <StatusBadge tone={STATUS_TONE[plugin.status]} label={plugin.status} />
        <StatusBadge tone={VERDICT_TONE[verdict]} label={`scan: ${verdict}`} />
        <span className="flex-1" />
        {manager && plugin.status === "scanned" ? (
          <Button
            size="sm"
            disabled={activate.isPending || (verdict === "warning" && !acknowledged)}
            onClick={() => {
              activate.mutate();
            }}
          >
            <Power aria-hidden="true" className="size-4" />
            {activate.isPending ? "Activating…" : "Activate"}
          </Button>
        ) : null}
        {manager && plugin.status === "active" ? (
          <Button
            size="sm"
            variant="outline"
            disabled={retire.isPending}
            onClick={() => {
              if (window.confirm(`Stop offering ${plugin.name} ${label} to agents?`)) {
                retire.mutate();
              }
            }}
          >
            <PowerOff aria-hidden="true" className="size-4" />
            Retire
          </Button>
        ) : null}
      </div>
      <p className="text-muted-foreground">
        Installed {new Date(plugin.created_at).toLocaleString()}
        {plugin.activated_at
          ? `, active since ${new Date(plugin.activated_at).toLocaleString()}`
          : ""}
      </p>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1.5">
        <dt className="text-muted-foreground">Tools</dt>
        <dd className="font-mono text-xs leading-5 break-all">
          {plugin.tools.join(", ") || "none"}
        </dd>
        <dt className="text-muted-foreground">Hosts</dt>
        <dd className="font-mono text-xs leading-5 break-all">
          {plugin.hosts.join(", ") || "none"}
        </dd>
        {server ? (
          <>
            <dt className="text-muted-foreground">MCP server</dt>
            <dd className="font-mono text-xs leading-5 break-all">{server}</dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">Sign-in</dt>
        <dd>
          {plugin.oauth
            ? "OAuth, refreshed by the platform"
            : plugin.has_token
              ? `token, sealed${plugin.token_fingerprint ? ` (${plugin.token_fingerprint})` : ""}`
              : "none"}
        </dd>
      </dl>
      {findings.length > 0 ? (
        <ul className="space-y-1" aria-label={`Scan findings for ${label}`}>
          {findings.map((finding, index) => (
            <li
              key={`${String(index)}-${finding.description}`}
              className={
                finding.severity === "CRITICAL"
                  ? "text-destructive"
                  : "text-amber-700 dark:text-amber-400"
              }
            >
              {finding.severity === "CRITICAL" ? "Blocked: " : "Warning: "}
              {finding.description}
              {finding.line !== null ? ` (line ${String(finding.line)})` : ""}
            </li>
          ))}
        </ul>
      ) : null}
      {plugin.status === "blocked" ? (
        <p className="text-muted-foreground">
          This version can never be switched on. Install a new version without the flagged text.
        </p>
      ) : null}
      {manager && plugin.status === "scanned" && verdict === "warning" ? (
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={acknowledged}
            onChange={(e) => {
              setAcknowledged(e.target.checked);
            }}
          />
          I have read the warnings and want agents to use these tools.
        </label>
      ) : null}
      {activate.error ? <ProblemAlert error={activate.error} /> : null}
      {retire.error ? <ProblemAlert error={retire.error} /> : null}
      <details>
        <summary className="cursor-pointer text-muted-foreground">Show the manifest</summary>
        <pre className="mt-2 max-h-80 overflow-auto rounded-md bg-muted p-3 text-xs">
          {JSON.stringify(plugin.manifest, null, 2)}
        </pre>
      </details>
    </li>
  );
}

function InstallForm({
  orgId,
  onInstalled,
}: {
  orgId: string;
  onInstalled: (plugin: Plugin) => Promise<void>;
}) {
  const [text, setText] = useState("");
  const [token, setToken] = useState("");
  const parsed = parseManifest(text);
  const install = useMutation({
    mutationFn: () => {
      if (!parsed.ok) throw new Error(parsed.error);
      const body = token ? { manifest: parsed.manifest, token } : { manifest: parsed.manifest };
      return call(
        api.POST("/api/v1/orgs/{org_id}/plugins", { params: { path: { org_id: orgId } }, body }),
      );
    },
    onSuccess: async (plugin) => {
      setToken(""); // sealed by the server; never kept in the page
      await onInstalled(plugin);
    },
  });
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    install.mutate();
  };
  return (
    <>
      <p className="mb-4 text-sm text-muted-foreground">
        Paste its manifest (JSON). Installing checks the endpoints, discovers an MCP server’s tools
        and scans every description for prompt injection.
      </p>
      <form aria-label="Install a plugin" className="space-y-4" onSubmit={onSubmit} noValidate>
        {install.error ? <ProblemAlert error={install.error} /> : null}
        <Field
          label="Manifest"
          error={text.trim() && !parsed.ok ? parsed.error : undefined}
          hint='{"name": "ticketing", "version": "1.0.0", "tools": [...]} or "mcp": {...}'
        >
          {(props) => (
            <Textarea
              {...props}
              rows={12}
              spellCheck={false}
              className="font-mono text-xs"
              value={text}
              onChange={(e) => {
                setText(e.target.value);
              }}
            />
          )}
        </Field>
        <Field
          label="Endpoint token (optional)"
          hint="Sent as a bearer token to the plugin’s endpoints. Sealed; never shown again."
        >
          {(props) => (
            <Input
              {...props}
              type="password"
              autoComplete="off"
              value={token}
              onChange={(e) => {
                setToken(e.target.value);
              }}
            />
          )}
        </Field>
        <Button type="submit" disabled={install.isPending || !parsed.ok}>
          {install.isPending ? "Checking…" : "Check and install"}
        </Button>
      </form>
    </>
  );
}

const PROVIDER_KIND: Record<Schemas["ProviderOut"]["kind"], string> = {
  anthropic: "Anthropic",
  openai: "OpenAI",
  gemini: "Google Gemini",
  openai_compatible: "OpenAI-compatible endpoint",
};

/** The model providers agents run on, read-only here: keys are managed on their own page. */
function ModelProviders() {
  const { org } = useSession();
  const orgId = org?.id ?? "";
  const manager = canManage(org?.role);
  const providers = useProviders(orgId);
  return (
    <section className="space-y-4" aria-labelledby="providers-title">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 id="providers-title" className="text-lg font-semibold tracking-tight">
            Model providers
          </h2>
          <p className="mt-0.5 max-w-2xl text-sm text-muted-foreground">
            The AI services your agents run on. Keys are added and tested on the providers page.
          </p>
        </div>
        <Link to="/settings/providers" className="text-sm font-medium text-accent hover:underline">
          Manage providers
        </Link>
      </div>
      {providers.isPending ? (
        <Skeleton className="h-20" />
      ) : providers.isError ? (
        <ProblemAlert error={providers.error} onRetry={() => void providers.refetch()} />
      ) : providers.data.items.length === 0 ? (
        <EmptyState title="No provider connected">
          {manager
            ? "Agents cannot run until a provider has a working key."
            : "An owner or admin has to connect one before agents can run."}
        </EmptyState>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2" aria-label="Model providers">
          {providers.data.items.map((provider) => (
            <li key={provider.id}>
              <Link to="/settings/providers" className={card}>
                <Tile name={provider.name} />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-2">
                    <span className="truncate font-medium">{provider.name}</span>
                    <span className="ml-auto shrink-0">
                      <ConnectionBadge status={provider.connection_status} />
                    </span>
                  </span>
                  <span className="mt-0.5 block truncate text-sm text-muted-foreground">
                    {provider.name === PROVIDER_KIND[provider.kind]
                      ? "Model provider"
                      : PROVIDER_KIND[provider.kind]}
                    {provider.scope === "platform" ? ", provided by the platform" : ""}
                  </span>
                </span>
                <ChevronRight
                  aria-hidden="true"
                  className="size-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5"
                />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
