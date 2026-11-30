/**
 * Settings → Integrations (17 §6): the organization's connections to project-management tools.
 * Tokens are write-only: the form posts one and clears it, and nothing reads it back. Whether a
 * connection works, and what it can reach, comes from the worker's check.
 */
import { KanbanSquare, Loader2, LogIn, Plus, RefreshCw, Trash2 } from "lucide-react";
import { type SubmitEvent, useState } from "react";
import { useSearchParams } from "react-router";

import { ApiProblem } from "@/api/http";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select } from "@/components/ui/field";
import {
  type Connection,
  CONNECTIONS_OP,
  DESIGN_PROVIDERS,
  PROVIDERS,
  goTo,
  type ProviderId,
  providerLabel,
  type SignInOption,
  useConnectionActions,
  useConnections,
  useSignIn,
  useSignInOptions,
  useInstallGitHubApp,
  useStartSignIn,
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
        <h1 className="text-2xl font-semibold md:text-[1.75rem]">Integrations</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Connect Jira, Azure DevOps, Linear, Trello or GitHub Projects with your own token.
          Projects then pull their items as requirements, and items move to in progress and in
          review as the features that build them run. Figma designs that anyone with the link can
          view open without a sign-in; sign in with Figma for the private ones your projects name as
          their design references. Tokens are encrypted before they are stored and never shown
          again; only the background worker can use one.
        </p>
      </div>
      {orgId ? <SignInReturn orgId={orgId} /> : null}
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
      {admin && available !== "missing" ? <SignInCard orgId={orgId} /> : null}
      {admin && available !== "missing" ? <AddConnection orgId={orgId} /> : null}
    </div>
  );
}

/** Where the tool sent the person back: the sign-in, followed until the worker has it. */
function SignInReturn({ orgId }: { orgId: string }) {
  const [params, setParams] = useSearchParams();
  const signInId = params.get("oauth");
  const refused = params.get("oauth_error");
  const signIn = useSignIn(orgId, signInId);
  if (refused) {
    return (
      <p role="alert" className="rounded-md border border-destructive p-3 text-sm text-destructive">
        {refused === "signed_out"
          ? "You were signed out while at the tool: sign in to AI Factory and try again."
          : "That sign-in link is not valid any more (used, expired or someone else's): try again."}
      </p>
    );
  }
  if (!signInId) return null;
  const found = signIn.data;
  const done = () => {
    setParams({}, { replace: true });
  };
  if (signIn.isError) return <ProblemAlert error={signIn.error} />;
  if (!found || found.status === "started" || found.status === "exchanging") {
    return (
      <p
        role="status"
        className="flex items-center gap-2 rounded-md border border-border p-3 text-sm"
      >
        <Loader2 aria-hidden="true" className="size-4 animate-spin" />
        Finishing the sign-in…
      </p>
    );
  }
  return (
    <div
      role={found.status === "failed" ? "alert" : "status"}
      className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border p-3 text-sm"
    >
      <span className={found.status === "failed" ? "text-destructive" : undefined}>
        {found.status === "connected"
          ? `Signed in to ${providerLabel(found.provider)}. The connection is being checked.`
          : `The sign-in to ${providerLabel(found.provider)} failed: ${found.error ?? "no reason was given"}.`}
      </span>
      <Button size="sm" variant="ghost" onClick={done}>
        Dismiss
      </Button>
    </div>
  );
}

/** Sign in with the tools this platform has an app for (E7). */
function SignInCard({ orgId }: { orgId: string }) {
  const options = useSignInOptions();
  const start = useStartSignIn(orgId);
  const install = useInstallGitHubApp(orgId);
  const [urls, setUrls] = useState<Record<string, string>>({});
  const items = options.data?.items ?? [];
  if (items.length === 0) return null;
  const begin = (option: SignInOption) => {
    if (option.kind === "trello") {
      if (option.authorize_url) goTo(option.authorize_url);
      return;
    }
    if (option.kind === "github_app") {
      install.mutate(undefined, {
        onSuccess: (started) => {
          goTo(started.authorize_url);
        },
      });
      return;
    }
    const url = (urls[option.provider] ?? "").trim();
    start.mutate(
      {
        provider: option.provider as
          "jira" | "azure_devops" | "linear" | "github_projects" | "figma",
        base_url: url || null,
      },
      {
        onSuccess: (started) => {
          goTo(started.authorize_url);
        },
      },
    );
  };
  return (
    <Card className="space-y-3">
      <div>
        <h2 className="text-lg font-semibold">Sign in</h2>
        <p className="text-sm text-muted-foreground">
          Sign in at the tool instead of pasting a token. The tool asks you to allow AI Factory, and
          the access it grants is kept encrypted and renewed by the worker.
        </p>
      </div>
      {start.error ? <ProblemAlert error={start.error} /> : null}
      {install.error ? <ProblemAlert error={install.error} /> : null}
      <ul className="space-y-3" aria-label="Sign-in options">
        {items.map((option) => (
          <li key={option.provider} className="flex flex-wrap items-end gap-2">
            {option.base_url ? (
              <div className="min-w-64 flex-1">
                <Field
                  label={`${option.label} ${
                    option.provider === "jira" ? "site (optional)" : "organization URL"
                  }`}
                >
                  {(props) => (
                    <Input
                      {...props}
                      type="url"
                      value={urls[option.provider] ?? ""}
                      placeholder={
                        option.provider === "jira"
                          ? "https://your-site.atlassian.net"
                          : "https://dev.azure.com/your-organization"
                      }
                      onChange={(e) => {
                        setUrls({ ...urls, [option.provider]: e.target.value });
                      }}
                    />
                  )}
                </Field>
              </div>
            ) : null}
            <Button
              size="sm"
              variant="outline"
              disabled={
                start.isPending ||
                install.isPending ||
                (option.base_url === "required" && !(urls[option.provider] ?? "").trim())
              }
              onClick={() => {
                begin(option);
              }}
            >
              <LogIn aria-hidden="true" className="size-4" />
              {option.kind === "github_app"
                ? "Install the AI Factory app on GitHub"
                : `Sign in with ${option.label}`}
            </Button>
          </li>
        ))}
      </ul>
    </Card>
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
        {connection.status === "connected" && DESIGN_PROVIDERS.includes(connection.provider) ? (
          <p className="text-sm text-muted-foreground">
            {`Opens the Figma designs your projects name as their design references${connection.checked_at ? `, checked ${formatDateTime(connection.checked_at)}` : ""}.`}
          </p>
        ) : connection.status === "connected" ? (
          <p className="text-sm text-muted-foreground">
            Reaches {connection.resources.length}{" "}
            {connection.resources.length === 1 ? "project or board" : "projects or boards"}
            {connection.checked_at ? `, checked ${formatDateTime(connection.checked_at)}` : ""}.
          </p>
        ) : null}
        <p className="font-mono text-xs text-muted-foreground">
          {connection.auth_kind === "github_app"
            ? "GitHub App installation"
            : connection.auth_kind === "oauth"
              ? "Signed in"
              : "Token"}{" "}
          {connection.token_fingerprint}
          {connection.auth_kind === "oauth" && connection.token_expires_at
            ? `, renewed before ${formatDateTime(connection.token_expires_at)}`
            : ""}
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
