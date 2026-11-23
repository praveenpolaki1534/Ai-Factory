/**
 * Account → API tokens (13 §2.3, 09 SC-03, FR-IAM-07). A token is shown once, right after it is
 * created: it is kept only in this component's state (the mutation result is reset at once) and
 * is gone when the panel is dismissed or the page is left. The list shows prefixes only.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, KeySquare, Trash2 } from "lucide-react";
import { type SubmitEvent, useId, useState } from "react";

import { api, ApiProblem, call, type Schemas } from "@/api/http";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select } from "@/components/ui/field";
import { useSession } from "@/features/session/org-context";

type Token = Schemas["ApiTokenOut"];
type Scope = Schemas["TokenScope"];

const TOKENS_KEY = ["api-tokens"] as const;
const EXPIRY_DAYS = [7, 30, 60, 90] as const;

const ACCESS: { scope: Scope; label: string; description: string }[] = [
  {
    scope: "read",
    label: "Read only",
    description: "View projects, documents and settings. Cannot change anything.",
  },
  {
    scope: "write",
    label: "Read and write",
    description:
      "Also create and edit projects and documents, with at most member and editor rights.",
  },
  {
    scope: "admin",
    label: "Full access",
    description: "Everything your role allows, including managing the organization.",
  },
];

const SCOPE_RANK: Record<Scope, number> = { read: 0, write: 1, admin: 2 };

function accessLabel(scopes: Scope[]): string {
  const top = scopes.reduce<Scope>((a, b) => (SCOPE_RANK[b] > SCOPE_RANK[a] ? b : a), "read");
  return ACCESS.find((a) => a.scope === top)?.label ?? top;
}

function formatDate(value: string | null): string {
  return value ? new Date(value).toLocaleDateString() : "Never";
}

export function TokensPage() {
  const client = useQueryClient();
  const tokens = useQuery({
    queryKey: TOKENS_KEY,
    queryFn: ({ signal }) => call(api.GET("/api/v1/auth/tokens", { signal })),
  });
  const revoke = useMutation({
    mutationFn: (tokenId: string) =>
      call(
        api.DELETE("/api/v1/auth/tokens/{token_id}", {
          params: { path: { token_id: tokenId } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: TOKENS_KEY }),
  });
  const [revealed, setRevealed] = useState<{ name: string; token: string } | null>(null);

  return (
    <div className="max-w-5xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold md:text-[1.75rem]">API tokens</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Personal tokens let scripts, CI jobs and the command line call the API as you. Each token
          works in one organization, never has more rights than your role there, and expires.
        </p>
      </div>

      {revealed ? (
        <RevealOnce
          name={revealed.name}
          token={revealed.token}
          onDone={() => {
            setRevealed(null);
          }}
        />
      ) : (
        <CreateTokenForm
          onCreated={async (name, token) => {
            setRevealed({ name, token });
            await client.invalidateQueries({ queryKey: TOKENS_KEY });
          }}
        />
      )}

      <Card className="space-y-3">
        <h2 className="text-lg font-semibold">Your tokens</h2>
        {revoke.error ? <ProblemAlert error={revoke.error} /> : null}
        {tokens.isPending ? (
          <Skeleton className="h-24" />
        ) : tokens.isError ? (
          <ProblemAlert error={tokens.error} onRetry={() => void tokens.refetch()} />
        ) : tokens.data.items.length === 0 ? (
          <EmptyState title="No tokens yet">
            Create one above to call the API from a script or CI.
          </EmptyState>
        ) : (
          <TokenTable
            items={tokens.data.items}
            revoking={revoke.isPending}
            onRevoke={(token) => {
              if (window.confirm(`Revoke "${token.name}"? Anything using it stops working.`)) {
                revoke.mutate(token.id);
              }
            }}
          />
        )}
      </Card>
    </div>
  );
}

function TokenTable({
  items,
  revoking,
  onRevoke,
}: {
  items: Token[];
  revoking: boolean;
  onRevoke: (token: Token) => void;
}) {
  return (
    <div className="overflow-x-auto rounded-md border border-border">
      <table className="w-full text-left text-sm">
        <thead className="bg-muted/50 text-muted-foreground">
          <tr>
            <th className="px-3 py-2 font-medium">Name</th>
            <th className="px-3 py-2 font-medium">Token</th>
            <th className="px-3 py-2 font-medium">Organization</th>
            <th className="px-3 py-2 font-medium">Access</th>
            <th className="px-3 py-2 font-medium">Last used</th>
            <th className="px-3 py-2 font-medium">Expires</th>
            <th className="px-3 py-2" aria-label="Actions" />
          </tr>
        </thead>
        <tbody>
          {items.map((token) => (
            <tr key={token.id} className="border-t border-border">
              <td className="px-3 py-2 font-medium">{token.name}</td>
              <td className="px-3 py-2 font-mono text-xs">{token.token_prefix}…</td>
              <td className="px-3 py-2">{token.organization.name}</td>
              <td className="px-3 py-2">{accessLabel(token.scopes)}</td>
              <td className="px-3 py-2 text-muted-foreground">
                {formatDate(token.last_used_at)}
                {token.last_used_ip ? ` · ${token.last_used_ip}` : ""}
              </td>
              <td className="px-3 py-2">
                {token.expired ? (
                  <StatusBadge tone="warn" label="Expired" />
                ) : (
                  formatDate(token.expires_at)
                )}
              </td>
              <td className="px-3 py-2 text-right">
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={revoking}
                  aria-label={`Revoke ${token.name}`}
                  onClick={() => {
                    onRevoke(token);
                  }}
                >
                  <Trash2 aria-hidden="true" className="size-4" />
                  Revoke
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CreateTokenForm({
  onCreated,
}: {
  onCreated: (name: string, token: string) => Promise<void>;
}) {
  const { me, org } = useSession();
  const [name, setName] = useState("");
  const [orgId, setOrgId] = useState(org?.id ?? me.organizations[0]?.id ?? "");
  const [scope, setScope] = useState<Scope>("read");
  const [days, setDays] = useState<number>(30);
  const accessId = useId();
  const headingId = useId();
  const create = useMutation({
    // The plain token goes straight to the reveal panel; the mutation result (kept in the
    // mutation cache) is only the new token's id.
    mutationFn: async () => {
      const created = await call(
        api.POST("/api/v1/auth/tokens", {
          body: { name, organization_id: orgId, scopes: [scope], expires_in_days: days },
        }),
      );
      setName("");
      await onCreated(created.name, created.token);
      return created.id;
    },
    gcTime: 0,
  });
  const fields = create.error instanceof ApiProblem ? create.error.fieldErrors() : {};
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    create.mutate();
  };

  return (
    <Card>
      <h2 id={headingId} className="mb-4 text-lg font-semibold">
        Create a token
      </h2>
      <form className="space-y-4" aria-labelledby={headingId} onSubmit={onSubmit} noValidate>
        {create.error && !Object.keys(fields).length ? <ProblemAlert error={create.error} /> : null}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <Field label="Name" error={fields.name} hint="What will use it, e.g. “CI deploy”.">
            {(props) => (
              <Input
                {...props}
                value={name}
                maxLength={120}
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <Field label="Organization" error={fields.organization_id}>
            {(props) => (
              <Select
                {...props}
                value={orgId}
                onChange={(e) => {
                  setOrgId(e.target.value);
                }}
              >
                {me.organizations.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Expires after" error={fields.expires_in_days}>
            {(props) => (
              <Select
                {...props}
                value={days}
                onChange={(e) => {
                  setDays(Number(e.target.value));
                }}
              >
                {EXPIRY_DAYS.map((d) => (
                  <option key={d} value={d}>
                    {d} days
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
        <fieldset className="space-y-2">
          <legend className="mb-1 text-sm font-medium">Access</legend>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            {ACCESS.map((option) => (
              <label
                key={option.scope}
                className="flex cursor-pointer items-start gap-2 rounded-md border border-border p-3 text-sm has-[:checked]:border-primary has-[:checked]:bg-muted/50"
              >
                <input
                  type="radio"
                  name={accessId}
                  value={option.scope}
                  checked={scope === option.scope}
                  onChange={() => {
                    setScope(option.scope);
                  }}
                  className="mt-0.5"
                />
                <span>
                  <span className="block font-medium">{option.label}</span>
                  <span className="block text-muted-foreground">{option.description}</span>
                </span>
              </label>
            ))}
          </div>
          {fields.scopes ? <p className="text-sm text-destructive">{fields.scopes}</p> : null}
        </fieldset>
        <Button type="submit" disabled={create.isPending || !name.trim() || !orgId}>
          <KeySquare aria-hidden="true" className="size-4" />
          {create.isPending ? "Creating…" : "Create token"}
        </Button>
      </form>
    </Card>
  );
}

function RevealOnce({ name, token, onDone }: { name: string; token: string; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  const inputId = useId();
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(token);
      setCopied(true);
    } catch {
      (document.getElementById(inputId) as HTMLInputElement | null)?.select();
    }
  };
  return (
    <Card className="space-y-3 border-primary">
      <h2 className="text-lg font-semibold">Copy your new token “{name}”</h2>
      <p role="status" className="text-sm">
        This is the only time it is shown. Store it in a password manager or your CI secret store.
      </p>
      <div className="flex flex-wrap gap-2">
        <label htmlFor={inputId} className="sr-only">
          New API token
        </label>
        <Input
          id={inputId}
          readOnly
          value={token}
          className="min-w-0 flex-1 font-mono text-xs"
          onFocus={(e) => {
            e.target.select();
          }}
        />
        <Button variant="outline" onClick={() => void copy()}>
          {copied ? (
            <Check aria-hidden="true" className="size-4" />
          ) : (
            <Copy aria-hidden="true" className="size-4" />
          )}
          {copied ? "Copied" : "Copy"}
        </Button>
        <Button onClick={onDone}>Done</Button>
      </div>
      <p className="text-sm text-muted-foreground">
        Use it as <code className="font-mono">Authorization: Bearer &lt;token&gt;</code>, for
        example <code className="font-mono">curl -H "Authorization: Bearer $AIFP_TOKEN" …</code>.
      </p>
    </Card>
  );
}
