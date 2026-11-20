/**
 * Admin → Providers (02 §8.9, FR-LLM-02, 13 §2.22). Keys are write-only: the form posts them and
 * clears the field; nothing ever reads a key back (09 SC-15). Statuses come from real tests run by
 * the worker, never assumed.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Plus, Trash2 } from "lucide-react";
import { type SubmitEvent, useState } from "react";

import { api, ApiProblem, call, type Schemas } from "@/api/http";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select } from "@/components/ui/field";
import { SessionBackendCard } from "@/features/providers/SessionBackendCard";
import { useSession } from "@/features/session/org-context";
import { canManage } from "@/features/session/queries";

type Provider = Schemas["ProviderOut"];
type Credential = Schemas["CredentialOut"];
type TestResult = Schemas["CredentialTestOut"];
type Kind = Schemas["ProviderCreate"]["kind"];

const KINDS: { value: Kind; label: string }[] = [
  { value: "anthropic", label: "Anthropic" },
  { value: "openai", label: "OpenAI (connection test in P2)" },
  { value: "gemini", label: "Google Gemini (connection test in P2)" },
  { value: "openai_compatible", label: "OpenAI-compatible (connection test in P2)" },
];

const CONNECTION: Record<Provider["connection_status"], { tone: Tone; label: string }> = {
  not_configured: { tone: "idle", label: "Not configured" },
  untested: { tone: "idle", label: "Not tested yet" },
  connected: { tone: "ok", label: "Connected" },
  invalid_key: { tone: "fail", label: "Invalid key" },
  unreachable: { tone: "warn", label: "Unreachable" },
};

function providersKey(orgId: string) {
  return ["providers", orgId] as const;
}

export function ConnectionBadge({ status }: { status: Provider["connection_status"] }) {
  const { tone, label } = CONNECTION[status];
  return <StatusBadge tone={tone} label={label} />;
}

export function ProvidersPage() {
  const { org } = useSession();
  const orgId = org?.id ?? "";
  const admin = canManage(org?.role);
  const providers = useQuery({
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

  return (
    <div className="max-w-4xl space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Model providers</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          API keys are encrypted before they are stored and are never shown again. Only the
          background worker can decrypt a key, to test it and (from P3) to run agents.
        </p>
      </div>
      {!admin ? (
        <p className="rounded-md border border-border p-3 text-sm">
          You can see connection status. Owners and admins manage providers and keys.
        </p>
      ) : null}
      {orgId ? <SessionBackendCard orgId={orgId} admin={admin} /> : null}
      {providers.isPending ? (
        <Skeleton className="h-32" />
      ) : providers.isError ? (
        <ProblemAlert error={providers.error} onRetry={() => void providers.refetch()} />
      ) : providers.data.items.length === 0 ? (
        <EmptyState title="No providers yet">
          {admin
            ? "Add Anthropic below, then add an API key from the Anthropic Console."
            : "An owner or admin has to add one."}
        </EmptyState>
      ) : (
        <div className="space-y-4">
          {providers.data.items.map((provider) => (
            <ProviderCard key={provider.id} orgId={orgId} provider={provider} admin={admin} />
          ))}
        </div>
      )}
      {admin ? <AddProvider orgId={orgId} /> : null}
    </div>
  );
}

function AddProvider({ orgId }: { orgId: string }) {
  const client = useQueryClient();
  const [kind, setKind] = useState<Kind>("anthropic");
  const [name, setName] = useState("Anthropic");
  const [baseUrl, setBaseUrl] = useState("");
  const create = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/models/providers", {
          params: { path: { org_id: orgId } },
          body: {
            kind,
            name: name.trim(),
            base_url: baseUrl.trim() || null,
            is_internal_endpoint: false,
          },
        }),
      ),
    onSuccess: () => {
      setBaseUrl("");
      void client.invalidateQueries({ queryKey: providersKey(orgId) });
    },
  });
  const fields = create.error instanceof ApiProblem ? create.error.fieldErrors() : {};
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    create.mutate();
  };
  return (
    <Card>
      <h2 className="mb-4 text-lg font-semibold">Add a provider</h2>
      <form className="grid grid-cols-1 gap-4 sm:grid-cols-2" onSubmit={onSubmit} noValidate>
        {create.error && !Object.keys(fields).length ? (
          <div className="sm:col-span-2">
            <ProblemAlert error={create.error} />
          </div>
        ) : null}
        <Field label="Provider" error={fields.kind}>
          {(props) => (
            <Select
              {...props}
              value={kind}
              onChange={(e) => {
                const next = e.target.value as Kind;
                setKind(next);
                setName(KINDS.find((k) => k.value === next)?.label.split(" (")[0] ?? next);
              }}
            >
              {KINDS.map((k) => (
                <option key={k.value} value={k.value}>
                  {k.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Display name" error={fields.name}>
          {(props) => (
            <Input
              {...props}
              value={name}
              onChange={(e) => {
                setName(e.target.value);
              }}
            />
          )}
        </Field>
        <div className="sm:col-span-2">
          <Field
            label="Base URL"
            error={fields.base_url}
            hint={
              kind === "openai_compatible"
                ? "Required. Public https endpoints only."
                : "Optional. Leave empty to use the provider's official endpoint."
            }
          >
            {(props) => (
              <Input
                {...props}
                type="url"
                placeholder="https://"
                value={baseUrl}
                onChange={(e) => {
                  setBaseUrl(e.target.value);
                }}
              />
            )}
          </Field>
        </div>
        <div>
          <Button type="submit" disabled={create.isPending || !name.trim()}>
            <Plus aria-hidden="true" className="size-4" />
            {create.isPending ? "Adding…" : "Add provider"}
          </Button>
        </div>
      </form>
    </Card>
  );
}

function ProviderCard({
  orgId,
  provider,
  admin,
}: {
  orgId: string;
  provider: Provider;
  admin: boolean;
}) {
  const client = useQueryClient();
  const refresh = () => client.invalidateQueries({ queryKey: providersKey(orgId) });
  const remove = useMutation({
    mutationFn: () =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/models/providers/{provider_id}", {
          params: { path: { org_id: orgId, provider_id: provider.id } },
        }),
      ),
    onSuccess: refresh,
  });
  return (
    <Card className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">{provider.name}</h2>
          <p className="text-sm text-muted-foreground">
            {provider.kind}
            {provider.base_url ? ` · ${provider.base_url}` : ""}
            {provider.scope === "platform" ? " · platform provider" : ""}
            {provider.status !== "active" ? ` · ${provider.status}` : ""}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <ConnectionBadge status={provider.connection_status} />
          {admin && provider.scope === "organization" ? (
            <Button
              variant="ghost"
              size="sm"
              aria-label={`Delete provider ${provider.name}`}
              disabled={remove.isPending}
              onClick={() => {
                if (window.confirm(`Delete ${provider.name} and its stored key?`)) remove.mutate();
              }}
            >
              <Trash2 aria-hidden="true" className="size-4" />
            </Button>
          ) : null}
        </div>
      </div>
      {remove.error ? <ProblemAlert error={remove.error} /> : null}
      {admin ? <CredentialSection orgId={orgId} provider={provider} onChanged={refresh} /> : null}
    </Card>
  );
}

function CredentialSection({
  orgId,
  provider,
  onChanged,
}: {
  orgId: string;
  provider: Provider;
  onChanged: () => Promise<void>;
}) {
  const client = useQueryClient();
  const key = ["credentials", orgId, provider.id] as const;
  const credentials = useQuery({
    queryKey: key,
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/models/providers/{provider_id}/credentials", {
          params: { path: { org_id: orgId, provider_id: provider.id } },
          signal,
        }),
      ),
  });
  const changed = async () => {
    await client.invalidateQueries({ queryKey: key });
    await onChanged();
  };
  if (credentials.isPending) return <Skeleton className="h-16" />;
  if (credentials.isError) return <ProblemAlert error={credentials.error} />;
  const credential = credentials.data.items[0];
  return credential ? (
    <CredentialView
      orgId={orgId}
      kind={provider.kind}
      credential={credential}
      onChanged={changed}
    />
  ) : (
    <KeyForm orgId={orgId} providerId={provider.id} onSaved={changed} />
  );
}

/** Write-only key input: the value lives only in this component until submit, then is cleared. */
function KeyForm({
  orgId,
  providerId,
  credentialId,
  onSaved,
  onCancel,
}: {
  orgId: string;
  providerId: string;
  credentialId?: string;
  onSaved: () => Promise<void>;
  onCancel?: () => void;
}) {
  const [label, setLabel] = useState("Main key");
  const [apiKey, setApiKey] = useState("");
  const save = useMutation({
    mutationFn: () =>
      credentialId
        ? call(
            api.POST("/api/v1/orgs/{org_id}/models/credentials/{credential_id}/rotate", {
              params: { path: { org_id: orgId, credential_id: credentialId } },
              body: { api_key: apiKey },
            }),
          )
        : call(
            api.POST("/api/v1/orgs/{org_id}/models/providers/{provider_id}/credentials", {
              params: { path: { org_id: orgId, provider_id: providerId } },
              body: { label: label.trim(), api_key: apiKey },
            }),
          ),
    onSettled: () => {
      setApiKey("");
    },
    onSuccess: onSaved,
  });
  const fields = save.error instanceof ApiProblem ? save.error.fieldErrors() : {};
  return (
    <form
      className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_2fr_auto] sm:items-end"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
      noValidate
    >
      {save.error && !Object.keys(fields).length ? (
        <div className="sm:col-span-3">
          <ProblemAlert error={save.error} />
        </div>
      ) : null}
      {credentialId ? (
        <p className="text-sm text-muted-foreground sm:self-center">Replace the stored key</p>
      ) : (
        <Field label="Label" error={fields.label}>
          {(props) => (
            <Input
              {...props}
              value={label}
              onChange={(e) => {
                setLabel(e.target.value);
              }}
            />
          )}
        </Field>
      )}
      <Field label="API key" error={fields.api_key}>
        {(props) => (
          <Input
            {...props}
            type="password"
            autoComplete="off"
            spellCheck={false}
            placeholder="Paste the key; it will not be shown again"
            value={apiKey}
            onChange={(e) => {
              setApiKey(e.target.value);
            }}
          />
        )}
      </Field>
      <div className="flex gap-2">
        <Button type="submit" disabled={save.isPending || apiKey.trim().length === 0}>
          <KeyRound aria-hidden="true" className="size-4" />
          {save.isPending ? "Saving…" : credentialId ? "Replace key" : "Save key"}
        </Button>
        {onCancel ? (
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
        ) : null}
      </div>
    </form>
  );
}

function CredentialView({
  orgId,
  kind,
  credential,
  onChanged,
}: {
  orgId: string;
  kind: Provider["kind"];
  credential: Credential;
  onChanged: () => Promise<void>;
}) {
  const [replacing, setReplacing] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);
  const path = { org_id: orgId, credential_id: credential.id };
  const test = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/models/credentials/{credential_id}/test", {
          params: { path },
        }),
      ),
    onSuccess: async (data) => {
      setResult(data);
      await onChanged();
    },
  });
  const remove = useMutation({
    mutationFn: () =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/models/credentials/{credential_id}", {
          params: { path },
        }),
      ),
    onSuccess: onChanged,
  });
  const testable = kind === "anthropic";

  return (
    <div className="space-y-3 rounded-md border border-border p-3">
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
        <dt className="text-muted-foreground">Key</dt>
        <dd>
          {credential.label} · <span className="font-mono">{credential.fingerprint}</span>
        </dd>
        <dt className="text-muted-foreground">Last test</dt>
        <dd>
          {credential.last_tested_at
            ? `${new Date(credential.last_tested_at).toLocaleString()}${
                credential.last_latency_ms !== null
                  ? ` · ${String(credential.last_latency_ms)} ms`
                  : ""
              }`
            : "Never"}
        </dd>
        {credential.last_error ? (
          <>
            <dt className="text-muted-foreground">Result</dt>
            <dd className="text-destructive">
              {credential.last_error.message ?? credential.last_error.code}
              {credential.last_error.http_status
                ? ` (HTTP ${String(credential.last_error.http_status)})`
                : ""}
            </dd>
          </>
        ) : null}
        {credential.rotated_at ? (
          <>
            <dt className="text-muted-foreground">Replaced</dt>
            <dd>{new Date(credential.rotated_at).toLocaleString()}</dd>
          </>
        ) : null}
      </dl>
      {result?.status === "pending" ? (
        <p className="text-sm" role="status">
          The test is queued: no worker answered within 20 seconds. The result will appear here when
          a worker runs it.
        </p>
      ) : null}
      {test.error ? <ProblemAlert error={test.error} /> : null}
      {remove.error ? <ProblemAlert error={remove.error} /> : null}
      {replacing ? (
        <KeyForm
          orgId={orgId}
          providerId={credential.provider_id}
          credentialId={credential.id}
          onCancel={() => {
            setReplacing(false);
          }}
          onSaved={async () => {
            setReplacing(false);
            setResult(null);
            await onChanged();
          }}
        />
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={!testable || test.isPending}
            title={testable ? undefined : "Connection tests for this provider arrive in P2"}
            onClick={() => {
              test.mutate();
            }}
          >
            {test.isPending ? "Testing…" : "Test connection"}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setReplacing(true);
            }}
          >
            Replace key
          </Button>
          <Button
            variant="ghost"
            size="sm"
            disabled={remove.isPending}
            onClick={() => {
              if (window.confirm("Delete this key? It cannot be recovered.")) remove.mutate();
            }}
          >
            <Trash2 aria-hidden="true" className="size-4" /> Delete key
          </Button>
          {!testable ? (
            <span className="text-sm text-muted-foreground">Connection test arrives in P2.</span>
          ) : null}
        </div>
      )}
    </div>
  );
}
