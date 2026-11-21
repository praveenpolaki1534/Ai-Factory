/**
 * Settings → Integrations (17 §6): the organization's connections to project-management tools.
 * Tokens are write-only: the form posts one and clears it, and nothing reads it back. Whether a
 * connection works, and what it can reach, comes from the worker's check.
 */
import { KanbanSquare, Plus, RefreshCw, Trash2 } from "lucide-react";
import { type SubmitEvent, useState } from "react";

import { ApiProblem } from "@/api/http";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select } from "@/components/ui/field";
import {
  type Connection,
  CONNECTIONS_OP,
  PROVIDERS,
  type ProviderId,
  providerLabel,
  useConnectionActions,
  useConnections,
} from "@/features/integrations/queries";
import { useSession } from "@/features/session/org-context";
import { canManage } from "@/features/session/queries";
import { formatDateTime } from "@/lib/format";

const STATUS: Record<Connection["status"], { tone: Tone; label: string }> = {
  checking: { tone: "idle", label: "Checking…" },
  connected: { tone: "ok", label: "Connected" },
  failed: { tone: "fail", label: "Check failed" },
};

export function IntegrationsPage() {
  const { org } = useSession();
  const orgId = org?.id ?? "";
  const admin = canManage(org?.role);
  const { available, query } = useConnections(orgId);
  return (
    <div className="max-w-4xl space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Integrations</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Connect Jira, Azure DevOps, Linear, Trello or GitHub Projects with your own token.
          Projects then pull their items as requirements, and items move to in progress and in
          review as the features that build them run. Tokens are encrypted before they are stored
          and never shown again; only the background worker can use one.
        </p>
      </div>
      {!admin ? (
        <p className="rounded-md border border-border p-3 text-sm">
          You can see the connections. Owners and admins add and remove them.
        </p>
      ) : null}
      {available === "missing" ? (
        <WaitingOnBackend operation={CONNECTIONS_OP} feature="Integrations" phase="E5" />
      ) : query.isPending ? (
        <Skeleton className="h-32" />
      ) : query.isError ? (
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      ) : query.data.items.length === 0 ? (
        <EmptyState title="No connections yet">
          {admin ? "Add one below." : "An owner or admin has to add one."} Every feature can still
          be built without any.
        </EmptyState>
      ) : (
        <ul className="space-y-3" aria-label="Connections">
          {query.data.items.map((connection) => (
            <ConnectionCard
              key={connection.id}
              orgId={orgId}
              connection={connection}
              admin={admin}
            />
          ))}
        </ul>
      )}
      {admin && available !== "missing" ? <AddConnection orgId={orgId} /> : null}
    </div>
  );
}

function ConnectionCard({
  orgId,
  connection,
  admin,
}: {
  orgId: string;
  connection: Connection;
  admin: boolean;
}) {
  const actions = useConnectionActions(orgId);
  const status = STATUS[connection.status];
  const account = typeof connection.account.name === "string" ? connection.account.name : null;
  return (
    <li>
      <Card className="space-y-2">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="flex items-center gap-2">
            <KanbanSquare aria-hidden="true" className="size-5 text-muted-foreground" />
            <div>
              <p className="font-medium">{connection.name}</p>
              <p className="text-xs text-muted-foreground">
                {providerLabel(connection.provider)}
                {connection.base_url ? ` · ${connection.base_url}` : ""}
                {account ? ` · as ${account}` : ""}
              </p>
            </div>
          </div>
          <StatusBadge tone={status.tone} label={status.label} />
        </div>
        {connection.status === "failed" && connection.error ? (
          <p role="alert" className="text-sm text-destructive">
            {connection.error}
          </p>
        ) : null}
        {connection.status === "connected" ? (
          <p className="text-sm text-muted-foreground">
            Reaches {connection.resources.length}{" "}
            {connection.resources.length === 1 ? "project or board" : "projects or boards"}
            {connection.checked_at ? `, checked ${formatDateTime(connection.checked_at)}` : ""}.
          </p>
        ) : null}
        <p className="font-mono text-xs text-muted-foreground">
          Token {connection.token_fingerprint}
        </p>
        {actions.check.error ? <ProblemAlert error={actions.check.error} /> : null}
        {actions.remove.error ? <ProblemAlert error={actions.remove.error} /> : null}
        {admin ? (
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={actions.check.isPending || connection.status === "checking"}
              onClick={() => {
                actions.check.mutate(connection.id);
              }}
            >
              <RefreshCw aria-hidden="true" className="size-4" />
              Check again
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={actions.remove.isPending}
              onClick={() => {
                if (
                  window.confirm(
                    `Remove ${connection.name}? Projects bound to it are unbound; what they pulled stays.`,
                  )
                ) {
                  actions.remove.mutate(connection.id);
                }
              }}
            >
              <Trash2 aria-hidden="true" className="size-4" />
              Remove
            </Button>
          </div>
        ) : null}
      </Card>
    </li>
  );
}

function AddConnection({ orgId }: { orgId: string }) {
  const { create } = useConnectionActions(orgId);
  const [provider, setProvider] = useState<ProviderId>("jira");
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [username, setUsername] = useState("");
  const [token, setToken] = useState("");
  const info = PROVIDERS.find((p) => p.id === provider) ?? PROVIDERS[0];
  const fields = create.error instanceof ApiProblem ? create.error.fieldErrors() : {};
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    if (!token) return;
    create.mutate(
      {
        provider,
        name: name.trim() || null,
        base_url: info?.url ? baseUrl.trim() || null : null,
        username: info?.username ? username.trim() || null : null,
        token,
      },
      {
        onSettled: () => {
          setToken(""); // never kept once sent
        },
        onSuccess: () => {
          setName("");
          setBaseUrl("");
          setUsername("");
        },
      },
    );
  };
  return (
    <Card>
      <h2 className="mb-4 text-lg font-semibold">Add a connection</h2>
      <form className="grid grid-cols-1 gap-4 sm:grid-cols-2" onSubmit={onSubmit} noValidate>
        {create.error && Object.keys(fields).length === 0 ? (
          <div className="sm:col-span-2">
            <ProblemAlert error={create.error} />
          </div>
        ) : null}
        <Field label="Tool" error={fields.provider}>
          {(props) => (
            <Select
              {...props}
              value={provider}
              onChange={(e) => {
                setProvider(e.target.value as ProviderId);
              }}
            >
              {PROVIDERS.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Name (optional)" error={fields.name}>
          {(props) => (
            <Input
              {...props}
              value={name}
              placeholder={info?.label}
              onChange={(e) => {
                setName(e.target.value);
              }}
            />
          )}
        </Field>
        {info?.url ? (
          <Field label={info.url.label} error={fields.base_url}>
            {(props) => (
              <Input
                {...props}
                type="url"
                value={baseUrl}
                placeholder={info.url?.placeholder}
                onChange={(e) => {
                  setBaseUrl(e.target.value);
                }}
              />
            )}
          </Field>
        ) : null}
        {info?.username ? (
          <Field label={info.username.label} error={fields.username}>
            {(props) => (
              <Input
                {...props}
                autoComplete="off"
                value={username}
                placeholder={info.username?.placeholder}
                onChange={(e) => {
                  setUsername(e.target.value);
                }}
              />
            )}
          </Field>
        ) : null}
        <div className="sm:col-span-2">
          <Field label="Token" error={fields.token} hint={info?.token}>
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
        </div>
        <div className="sm:col-span-2">
          <Button type="submit" size="sm" disabled={create.isPending || !token}>
            <Plus aria-hidden="true" className="size-4" />
            {create.isPending ? "Connecting…" : "Connect"}
          </Button>
        </div>
      </form>
    </Card>
  );
}
