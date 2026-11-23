import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, Save } from "lucide-react";
import { useState } from "react";

import { canTry, useEndpoint } from "@/api/capabilities";
import { ApiProblem, api, call, type Schemas } from "@/api/http";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/field";
import { humanize, tierLabel } from "@/features/execution/roles";
import { EFFORTS, type Effort, PROVIDERS, type Tier, TIERS } from "@/features/routing/queries";
import { useSession } from "@/features/session/org-context";
import { formatDateTime } from "@/lib/format";

function fetchPolicy(signal?: AbortSignal) {
  return call(api.GET("/api/v1/admin/routing-policy", signal ? { signal } : {}));
}

/** The GET response type: the generated component types `effort` as a 3-tuple, the path response as a list. */
type Policy = Awaited<ReturnType<typeof fetchPolicy>>;
type Rules = Policy["rules"];
type Route = Rules["table"][string];
type TaskList = "downgradable_task_types" | "never_downgrade" | "batch_eligible";

const KEY = ["admin", "routing-policy"] as const;
const LISTS: readonly { key: TaskList; label: string; title: string }[] = [
  {
    key: "downgradable_task_types",
    label: "May downgrade",
    title: "May move to a cheaper tier when the budget policy asks for it",
  },
  { key: "never_downgrade", label: "Never downgrade", title: "Always keeps its tier" },
  { key: "batch_eligible", label: "Batch", title: "May use the provider's batch API" },
];

/**
 * `/admin/routing`: the platform routing policy every organization's rules apply on top of
 * (06 §5, 13 §2.22). Platform admins only; each save is a new version.
 */
export function PlatformRoutingPage() {
  const { me } = useSession();
  const admin = me.user.is_platform_admin;
  const available = useEndpoint("GET /api/v1/admin/routing-policy");
  const policy = useQuery({
    queryKey: KEY,
    queryFn: ({ signal }) => fetchPolicy(signal),
    enabled: admin && canTry(available),
  });
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold md:text-[1.75rem]">Platform routing policy</h1>
        <p className="text-sm text-muted-foreground">
          The default tier, effort and output limit for every kind of work. Organizations narrow it
          with their own rules; they cannot widen it.
        </p>
      </div>
      {!admin ? (
        <EmptyState title="Platform admins only">
          Your organization&apos;s rules are under Settings → Model routing.
        </EmptyState>
      ) : available === "missing" ? (
        <WaitingOnBackend
          operation="GET /api/v1/admin/routing-policy"
          feature="The platform routing policy"
          phase="P2"
        />
      ) : policy.isPending ? (
        <Skeleton className="h-96" />
      ) : policy.isError ? (
        <ProblemAlert error={policy.error} onRetry={() => void policy.refetch()} />
      ) : (
        <Editor key={policy.data.version} policy={policy.data} />
      )}
    </div>
  );
}

function Editor({ policy }: { policy: Policy }) {
  const client = useQueryClient();
  const [draft, setDraft] = useState<Rules>(policy.rules);
  const save = useMutation({
    mutationFn: (rules: Rules) =>
      call(api.PUT("/api/v1/admin/routing-policy", { body: rules as Schemas["PlatformRules"] })),
    onSuccess: (saved) => {
      client.setQueryData(KEY, saved);
      // Every organization's effective policy is derived from this one.
      void client.invalidateQueries({ queryKey: ["org"] });
      toast.ok(
        "Platform policy saved",
        `Version ${String(saved.version)} applies to new model calls.`,
      );
    },
    onError: (error) => {
      toast.error("Could not save the platform policy", error);
    },
  });
  const dirty = JSON.stringify(draft) !== JSON.stringify(policy.rules);
  const invalid =
    draft.allowed_providers.length === 0 ||
    draft.fallback.max_tokens < 1 ||
    Object.values(draft.table).some((r) => r.max_tokens < 1);
  const fieldErrors = save.error instanceof ApiProblem ? save.error.fieldErrors() : {};
  const update = (patch: Partial<Rules>) => {
    setDraft((d) => ({ ...d, ...patch }));
  };
  const setRoute = (task: string, patch: Partial<Route>) => {
    const current = draft.table[task];
    if (current) update({ table: { ...draft.table, [task]: { ...current, ...patch } } });
  };
  const toggle = (list: TaskList, task: string, on: boolean) => {
    const current = (draft[list] ?? []) as string[];
    const next = on ? [...current, task] : current.filter((t) => t !== task);
    update({ [list]: next });
  };
  const rows = Object.entries(draft.table).sort(([a], [b]) => a.localeCompare(b));

  return (
    <div className="space-y-6">
      <div className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-card/95 px-4 py-3 backdrop-blur">
        <p className="text-sm text-muted-foreground">
          {policy.seeded
            ? `Version ${String(policy.version)}, saved ${formatDateTime(policy.updated_at)}.`
            : "Built-in defaults; nothing has been saved yet."}
          {dirty ? " You have unsaved changes." : ""}
        </p>
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="ghost"
            disabled={!dirty || save.isPending}
            onClick={() => {
              setDraft(policy.rules);
            }}
          >
            <RotateCcw aria-hidden="true" className="size-4" /> Discard
          </Button>
          <Button
            size="sm"
            disabled={!dirty || invalid || save.isPending}
            onClick={() => {
              save.mutate(draft);
            }}
          >
            <Save aria-hidden="true" className="size-4" /> Save for every organization
          </Button>
        </div>
      </div>
      {save.error && Object.keys(fieldErrors).length > 0 ? (
        <ProblemAlert error={save.error} />
      ) : null}

      <section
        aria-label="Guardrails"
        className="space-y-4 rounded-xl border border-border bg-card p-5"
      >
        <h2 className="font-semibold">Guardrails</h2>
        <div className="grid grid-cols-1 gap-5 text-sm md:grid-cols-2">
          <fieldset className="space-y-2">
            <legend className="font-medium">Allowed providers</legend>
            <div className="flex flex-wrap gap-x-4 gap-y-1">
              {PROVIDERS.map((p) => (
                <label key={p} className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    className="size-4 accent-[#2563EB]"
                    checked={draft.allowed_providers.includes(p)}
                    onChange={(e) => {
                      update({
                        allowed_providers: e.target.checked
                          ? [...draft.allowed_providers, p]
                          : draft.allowed_providers.filter((x) => x !== p),
                      });
                    }}
                  />
                  {humanize(p)}
                </label>
              ))}
            </div>
            {draft.allowed_providers.length === 0 ? (
              <p className="text-destructive">Allow at least one provider.</p>
            ) : null}
          </fieldset>
          <label className="space-y-1">
            <span className="block font-medium">Highest effort</span>
            <Select
              className="w-40"
              value={draft.max_effort}
              onChange={(e) => {
                update({ max_effort: e.target.value as Effort });
              }}
            >
              {EFFORTS.map((e) => (
                <option key={e} value={e}>
                  {humanize(e)}
                </option>
              ))}
            </Select>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              className="size-4 accent-[#2563EB]"
              checked={draft.zdr_required}
              onChange={(e) => {
                update({ zdr_required: e.target.checked });
              }}
            />
            Require zero data retention
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              className="size-4 accent-[#2563EB]"
              checked={draft.local_only}
              onChange={(e) => {
                update({ local_only: e.target.checked });
              }}
            />
            Self-hosted models only
          </label>
        </div>
      </section>

      <section
        aria-label="Routing table"
        className="space-y-4 rounded-xl border border-border bg-card p-5"
      >
        <div>
          <h2 className="font-semibold">Routing table</h2>
          <p className="text-sm text-muted-foreground">
            Effort rises with each attempt: first try, first retry, second retry.
          </p>
        </div>
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="border-b border-border text-left text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">
                  Task type
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Tier
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Effort by attempt
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Output tokens
                </th>
                {LISTS.map((l) => (
                  <th key={l.key} scope="col" className="px-3 py-2 font-medium" title={l.title}>
                    {l.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map(([task, route]) => (
                <tr key={task}>
                  <th scope="row" className="px-3 py-1.5 text-left font-normal">
                    {humanize(task)}
                    <span className="block text-xs text-muted-foreground">
                      {humanize(route.role)}
                    </span>
                  </th>
                  <td className="px-3 py-1.5">
                    <TierSelect
                      label={`Tier for ${humanize(task)}`}
                      value={route.tier}
                      onChange={(tier) => {
                        setRoute(task, { tier });
                      }}
                    />
                  </td>
                  <td className="px-3 py-1.5 whitespace-nowrap">
                    {route.effort.map((effort, attempt) => (
                      <EffortSelect
                        // Attempt slots are positional and fixed (three per route).
                        key={attempt}
                        label={`Effort for ${humanize(task)}, attempt ${String(attempt + 1)}`}
                        value={effort}
                        onChange={(next) => {
                          const efforts = [...route.effort];
                          efforts[attempt] = next;
                          setRoute(task, { effort: efforts });
                        }}
                      />
                    ))}
                  </td>
                  <td className="px-3 py-1.5">
                    <TokensInput
                      label={`Output tokens for ${humanize(task)}`}
                      value={route.max_tokens}
                      onChange={(max_tokens) => {
                        setRoute(task, { max_tokens });
                      }}
                    />
                  </td>
                  {LISTS.map((l) => (
                    <td key={l.key} className="px-3 py-1.5">
                      <input
                        type="checkbox"
                        aria-label={`${l.label}: ${humanize(task)}`}
                        className="size-4 accent-[#2563EB]"
                        checked={((draft[l.key] ?? []) as string[]).includes(task)}
                        onChange={(e) => {
                          toggle(l.key, task, e.target.checked);
                        }}
                      />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section
        aria-label="Fallback route"
        className="space-y-3 rounded-xl border border-border bg-card p-5 text-sm"
      >
        <div>
          <h2 className="font-semibold">Fallback route</h2>
          <p className="text-muted-foreground">Used for a task type the table does not list.</p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <TierSelect
            label="Fallback tier"
            value={draft.fallback.tier}
            onChange={(tier) => {
              update({ fallback: { ...draft.fallback, tier } });
            }}
          />
          <EffortSelect
            label="Fallback effort"
            value={draft.fallback.effort}
            onChange={(effort) => {
              update({ fallback: { ...draft.fallback, effort } });
            }}
          />
          <TokensInput
            label="Fallback output tokens"
            value={draft.fallback.max_tokens}
            onChange={(max_tokens) => {
              update({ fallback: { ...draft.fallback, max_tokens } });
            }}
          />
        </div>
      </section>
    </div>
  );
}

function TierSelect({
  label,
  value,
  onChange,
}: {
  label: string;
  value: Tier;
  onChange: (tier: Tier) => void;
}) {
  return (
    <Select
      aria-label={label}
      className="h-8 w-auto py-0 text-xs"
      value={value}
      onChange={(e) => {
        onChange(e.target.value as Tier);
      }}
    >
      {TIERS.map((t) => (
        <option key={t} value={t}>
          {tierLabel(t)}
        </option>
      ))}
    </Select>
  );
}

function EffortSelect({
  label,
  value,
  onChange,
}: {
  label: string;
  value: Effort;
  onChange: (effort: Effort) => void;
}) {
  return (
    <Select
      aria-label={label}
      className="mr-1 inline-block h-8 w-auto py-0 text-xs"
      value={value}
      onChange={(e) => {
        onChange(e.target.value as Effort);
      }}
    >
      {EFFORTS.map((x) => (
        <option key={x} value={x}>
          {humanize(x)}
        </option>
      ))}
    </Select>
  );
}

function TokensInput({
  label,
  value,
  onChange,
}: {
  label: string;
  value: number;
  onChange: (tokens: number) => void;
}) {
  return (
    <Input
      aria-label={label}
      inputMode="numeric"
      className="h-8 w-24 py-0 text-xs"
      aria-invalid={value < 1}
      value={value === 0 ? "" : String(value)}
      onChange={(e) => {
        const n = Number(e.target.value.replace(/\D/g, ""));
        onChange(Number.isFinite(n) ? n : 0);
      }}
    />
  );
}
