/**
 * Organization plugins (FR-PLG-03/04, 13 §2.2b; backend P10 slices 4-8): custom tools an
 * organization offers its agents, by manifest. A manifest declares HTTP tools (an https endpoint
 * each) and/or a remote MCP server whose tools are discovered when it is installed.
 *
 * Installing validates the manifest, checks every endpoint against the platform's outbound rules
 * and scans every text a model would read for prompt injection: a critical finding blocks the
 * version for good, warnings must be acknowledged before it is activated. The endpoint token is
 * sealed and never shown again. Owners and admins install and activate; everyone reads.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plug, Power, PowerOff } from "lucide-react";
import { type SubmitEvent, useMemo, useState } from "react";

import { api, call, type Schemas } from "@/api/http";
import { EndpointGate } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Textarea } from "@/components/ui/field";
import { scanOf, type Verdict } from "@/features/playbooks/playbooks";
import { groupPlugins, mcpServerOf, parseManifest } from "@/features/plugins/plugins";
import { useSession } from "@/features/session/org-context";
import { canManage } from "@/features/session/queries";

type Plugin = Schemas["PluginOut"];

const STATUS_TONE: Record<Plugin["status"], Tone> = {
  active: "ok",
  scanned: "idle",
  blocked: "fail",
  retired: "idle",
};

const VERDICT_TONE: Record<Verdict, Tone> = { clean: "ok", warning: "warn", critical: "fail" };

export function PluginsPage() {
  return (
    <div className="max-w-4xl space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <Plug aria-hidden="true" className="size-6 text-accent" />
          Plugins
        </h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Tools your organization offers its agents: your own HTTP endpoints or a remote MCP server.
          Agents’ tool input goes to the endpoints you name; every answer comes back scanned and
          marked as outside data.
        </p>
      </div>
      <EndpointGate
        operation="GET /api/v1/orgs/{org_id}/plugins"
        feature="Organization plugins"
        phase="P10"
      >
        <Plugins />
      </EndpointGate>
    </div>
  );
}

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

  return (
    <>
      {manager ? <InstallForm orgId={orgId} onInstalled={refresh} /> : null}
      {plugins.isPending ? (
        <Skeleton className="h-32" />
      ) : plugins.isError ? (
        <ProblemAlert error={plugins.error} onRetry={() => void plugins.refetch()} />
      ) : groups.length === 0 ? (
        <EmptyState title="No plugins yet">
          {manager
            ? "Install one above from its manifest."
            : "An owner or admin of the organization can install one."}
        </EmptyState>
      ) : (
        <ul className="space-y-4" aria-label="Plugins">
          {groups.map((group) => (
            <li key={group.name}>
              <Card className="space-y-3">
                <h2 className="font-mono text-sm font-semibold">{group.name}</h2>
                <ul className="divide-y divide-border rounded-md border border-border">
                  {group.versions.map((plugin) => (
                    <VersionRow
                      key={plugin.id}
                      plugin={plugin}
                      orgId={orgId}
                      manager={manager}
                      onChanged={refresh}
                    />
                  ))}
                </ul>
              </Card>
            </li>
          ))}
        </ul>
      )}
    </>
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
    <li className="space-y-2 px-3 py-3 text-sm" aria-label={`${plugin.name} ${label}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">v{plugin.version}</span>
        <StatusBadge tone={STATUS_TONE[plugin.status]} label={plugin.status} />
        <StatusBadge tone={VERDICT_TONE[verdict]} label={`scan: ${verdict}`} />
        <span className="text-muted-foreground">
          installed {new Date(plugin.created_at).toLocaleString()}
          {plugin.activated_at
            ? `, active since ${new Date(plugin.activated_at).toLocaleString()}`
            : ""}
        </span>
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
            variant="ghost"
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
      <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1">
        <dt className="text-muted-foreground">Tools</dt>
        <dd className="font-mono text-xs">{plugin.tools.join(", ") || "none"}</dd>
        <dt className="text-muted-foreground">Hosts</dt>
        <dd className="font-mono text-xs">{plugin.hosts.join(", ") || "none"}</dd>
        {server ? (
          <>
            <dt className="text-muted-foreground">MCP server</dt>
            <dd className="font-mono text-xs break-all">{server}</dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">Token</dt>
        <dd>
          {plugin.has_token
            ? `sealed${plugin.token_fingerprint ? ` (${plugin.token_fingerprint})` : ""}`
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

function InstallForm({ orgId, onInstalled }: { orgId: string; onInstalled: () => Promise<void> }) {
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
    onSuccess: async () => {
      setToken(""); // sealed by the server; never kept in the page
      await onInstalled();
    },
  });
  const installed = install.data;
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    install.mutate();
  };
  return (
    <Card>
      <h2 className="mb-1 text-lg font-semibold">Install a plugin</h2>
      <p className="mb-4 text-sm text-muted-foreground">
        Paste its manifest (JSON). Installing checks the endpoints, discovers an MCP server’s tools
        and scans every description; nothing reaches agents until a version is activated.
      </p>
      <form aria-label="Install a plugin" className="space-y-3" onSubmit={onSubmit} noValidate>
        {install.error ? <ProblemAlert error={install.error} /> : null}
        <Field
          label="Manifest"
          error={text.trim() && !parsed.ok ? parsed.error : undefined}
          hint='{"name": "ticketing", "version": "1.0.0", "tools": [...]} or "mcp": {...}'
        >
          {(props) => (
            <Textarea
              {...props}
              rows={10}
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
      {installed ? (
        <p role="status" className="mt-3 text-sm">
          Installed {installed.name} v{installed.version} with {installed.tools.length} tool
          {installed.tools.length === 1 ? "" : "s"}:{" "}
          {installed.status === "blocked"
            ? "blocked by the injection check. It can never be activated."
            : scanOf(installed).verdict === "warning"
              ? "it has warnings to read before you activate it."
              : "the check found nothing. Activate it below when ready."}
        </p>
      ) : null}
    </Card>
  );
}
