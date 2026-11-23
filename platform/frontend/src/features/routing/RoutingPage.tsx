import { FlaskConical, History, RotateCcw, Save } from "lucide-react";
import { useMemo, useState } from "react";

import { ApiProblem } from "@/api/http";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/field";
import { humanize, tierLabel } from "@/features/execution/roles";
import {
  cleanRules,
  EFFORTS,
  editableRules,
  type Model,
  type OrgRules,
  PROVIDERS,
  type RoutingPolicy,
  type SimulateIn,
  type SimulateOut,
  type Tier,
  TIERS,
  useOrgModels,
  useRoutingPolicy,
  useRoutingVersions,
  useSaveRoutingPolicy,
  useSimulate,
} from "@/features/routing/queries";
import { useSession } from "@/features/session/org-context";
import { canManage } from "@/features/session/queries";
import { formatDateTime } from "@/lib/format";
import { formatUsd } from "@/lib/money";
import { cn } from "@/lib/utils";

type Draft = Required<OrgRules>;

/** `/settings/routing`: how agents pick models in this organization (06 §5, 13 §2.22). */
export function RoutingPage() {
  const { org } = useSession();
  const orgId = org?.id ?? "";
  const manage = canManage(org?.role);
  const policy = useRoutingPolicy(orgId);

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold md:text-[1.75rem]">Model routing</h1>
        <p className="text-sm text-muted-foreground">
          Which models the agents use for each kind of work. Your rules apply on top of the platform
          policy
          {policy.query.data?.platform_version
            ? ` (version ${String(policy.query.data.platform_version)})`
            : ""}
          .{manage ? "" : " Organization owners and admins can change them."}
        </p>
      </div>
      {policy.available === "missing" ? (
        <WaitingOnBackend
          operation="GET /api/v1/orgs/{org_id}/routing-policy"
          feature="Model routing"
          phase="P2"
        />
      ) : policy.query.isPending ? (
        <Skeleton className="h-96" />
      ) : policy.query.isError ? (
        <ProblemAlert error={policy.query.error} onRetry={() => void policy.query.refetch()} />
      ) : (
        <Editor
          key={policy.query.data.version}
          orgId={orgId}
          policy={policy.query.data}
          manage={manage}
        />
      )}
    </div>
  );
}

function Editor({
  orgId,
  policy,
  manage,
}: {
  orgId: string;
  policy: RoutingPolicy;
  manage: boolean;
}) {
  const [draft, setDraft] = useState<Draft>(() => editableRules(policy.rules));
  const save = useSaveRoutingPolicy(orgId);
  const models = useOrgModels(orgId);
  const original = useMemo(
    () => JSON.stringify(cleanRules(editableRules(policy.rules))),
    [policy.rules],
  );
  const dirty = JSON.stringify(cleanRules(draft)) !== original;
  const fieldErrors =
    save.mutation.error instanceof ApiProblem ? save.mutation.error.fieldErrors() : {};
  const update = (patch: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...patch }));
  };

  return (
    <div className="space-y-6">
      {manage ? (
        <div className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-card/95 px-4 py-3 backdrop-blur">
          <p className="text-sm text-muted-foreground">
            Version {policy.version}
            {policy.updated_at
              ? `, saved ${formatDateTime(policy.updated_at)}`
              : ", platform defaults only"}
            .{dirty ? " You have unsaved changes." : ""}
          </p>
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="ghost"
              disabled={!dirty || save.mutation.isPending}
              onClick={() => {
                setDraft(editableRules(policy.rules));
              }}
            >
              <RotateCcw aria-hidden="true" className="size-4" /> Discard
            </Button>
            <Button
              size="sm"
              disabled={!dirty || save.mutation.isPending || save.available === "missing"}
              onClick={() => {
                save.mutation.mutate(
                  { rules: cleanRules(draft), version: policy.version },
                  {
                    onSuccess: (saved) => {
                      toast.ok(
                        "Routing saved",
                        `Version ${String(saved.version)} applies to new model calls.`,
                      );
                    },
                    onError: (error) => {
                      toast.error(
                        error instanceof ApiProblem && error.status === 412
                          ? "Someone else changed the policy; reload to see their version"
                          : "Could not save the routing policy",
                        error,
                      );
                    },
                  },
                );
              }}
            >
              <Save aria-hidden="true" className="size-4" /> Save changes
            </Button>
          </div>
        </div>
      ) : null}
      {save.mutation.error && Object.keys(fieldErrors).length > 0 ? (
        <ProblemAlert error={save.mutation.error} />
      ) : null}

      <Guardrails
        draft={draft}
        effective={policy.effective}
        manage={manage}
        models={models.data?.items ?? []}
        update={update}
      />
      <TierModels draft={draft} manage={manage} models={models.data?.items ?? []} update={update} />
      <TaskTable draft={draft} policy={policy} manage={manage} update={update} />
      <Simulator orgId={orgId} taskTypes={Object.keys(policy.effective.table)} dirty={dirty} />
      {manage ? (
        <Versions
          orgId={orgId}
          onRestore={(rules) => {
            setDraft(editableRules(rules));
            toast.info("Version loaded into the editor", "Review it, then save to make it active.");
          }}
        />
      ) : null}
    </div>
  );
}

function Section({
  title,
  children,
  description,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <section aria-label={title} className="space-y-4 rounded-xl border border-border bg-card p-5">
      <div>
        <h2 className="font-semibold">{title}</h2>
        {description ? <p className="text-sm text-muted-foreground">{description}</p> : null}
      </div>
      {children}
    </section>
  );
}

type Effective = RoutingPolicy["effective"];

function Guardrails({
  draft,
  effective,
  manage,
  models,
  update,
}: {
  draft: Draft;
  effective: Effective;
  manage: boolean;
  models: Model[];
  update: (patch: Partial<Draft>) => void;
}) {
  const customProviders = draft.allowed_providers !== null;
  const yesNo = (value: boolean) => (value ? "Yes" : "No");
  return (
    <Section title="Guardrails" description="Limits every agent call must respect.">
      <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
        <fieldset className="space-y-2" disabled={!manage}>
          <legend className="text-sm font-medium">Allowed providers</legend>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              className="size-4 accent-[#2563EB]"
              checked={!customProviders}
              onChange={(e) => {
                update({
                  allowed_providers: e.target.checked ? null : [...effective.allowed_providers],
                });
              }}
            />
            Platform default ({effective.allowed_providers.map(humanize).join(", ") || "none"})
          </label>
          {customProviders ? (
            <div className="flex flex-wrap gap-3 pl-6">
              {PROVIDERS.map((p) => (
                <label key={p} className="flex items-center gap-1.5 text-sm">
                  <input
                    type="checkbox"
                    className="size-4 accent-[#2563EB]"
                    checked={draft.allowed_providers?.includes(p) ?? false}
                    onChange={(e) => {
                      const current = draft.allowed_providers ?? [];
                      update({
                        allowed_providers: e.target.checked
                          ? [...current, p]
                          : current.filter((x) => x !== p),
                      });
                    }}
                  />
                  {humanize(p)}
                </label>
              ))}
            </div>
          ) : null}
        </fieldset>

        <label className="space-y-1.5 text-sm">
          <span className="block font-medium">Highest effort</span>
          <Select
            disabled={!manage}
            value={draft.max_effort ?? ""}
            onChange={(e) => {
              update({
                max_effort: e.target.value === "" ? null : (e.target.value as Draft["max_effort"]),
              });
            }}
          >
            <option value="">Platform default ({effective.max_effort})</option>
            {EFFORTS.map((e) => (
              <option key={e} value={e}>
                {humanize(e)}
              </option>
            ))}
          </Select>
        </label>

        <TriState
          label="Zero data retention required"
          value={draft.zdr_required}
          platform={yesNo(effective.zdr_required)}
          disabled={!manage}
          onChange={(v) => {
            update({ zdr_required: v });
          }}
        />
        <TriState
          label="Self-hosted models only"
          value={draft.local_only}
          platform={yesNo(effective.local_only)}
          disabled={!manage}
          onChange={(v) => {
            update({ local_only: v });
          }}
        />
      </div>

      <fieldset className="space-y-2" disabled={!manage}>
        <legend className="text-sm font-medium">Models the agents must not use</legend>
        {models.length === 0 ? (
          <p className="text-sm text-muted-foreground">No models visible to this organization.</p>
        ) : (
          <ul className="grid grid-cols-1 gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
            {models.map((m) => (
              <li key={m.id}>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="size-4 accent-[#DC2626]"
                    checked={draft.disabled_models.includes(m.model_id)}
                    onChange={(e) => {
                      update({
                        disabled_models: e.target.checked
                          ? [...draft.disabled_models, m.model_id]
                          : draft.disabled_models.filter((x) => x !== m.model_id),
                      });
                    }}
                  />
                  <span className="truncate" title={m.model_id}>
                    {m.display_name}
                  </span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {humanize(m.provider.kind)}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        )}
      </fieldset>
    </Section>
  );
}

function TriState({
  label,
  value,
  platform,
  disabled,
  onChange,
}: {
  label: string;
  value: boolean | null;
  platform: string;
  disabled: boolean;
  onChange: (value: boolean | null) => void;
}) {
  return (
    <label className="space-y-1.5 text-sm">
      <span className="block font-medium">{label}</span>
      <Select
        disabled={disabled}
        value={value === null ? "" : value ? "yes" : "no"}
        onChange={(e) => {
          onChange(e.target.value === "" ? null : e.target.value === "yes");
        }}
      >
        <option value="">Platform default ({platform})</option>
        <option value="yes">Yes</option>
        <option value="no">No</option>
      </Select>
    </label>
  );
}

function TierModels({
  draft,
  manage,
  models,
  update,
}: {
  draft: Draft;
  manage: boolean;
  models: Model[];
  update: (patch: Partial<Draft>) => void;
}) {
  return (
    <Section
      title="Preferred model per tier"
      description="The router prefers this model when it picks a tier; it still falls back when the model is unavailable or over budget."
    >
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        {TIERS.map((tier) => {
          // Eligible: allowed for the tier, enabled and priced (06 §5; the server checks again).
          const eligible = models.filter(
            (m) =>
              m.enabled && m.tier_eligibility.includes(tier) && m.pricing_status !== "unverified",
          );
          return (
            <label key={tier} className="space-y-1.5 text-sm">
              <span className="block font-medium">{tierLabel(tier)}</span>
              <Select
                disabled={!manage}
                value={draft.tier_models[tier] ?? ""}
                onChange={(e) => {
                  update({ tier_models: { ...draft.tier_models, [tier]: e.target.value } });
                }}
              >
                <option value="">Router&apos;s choice</option>
                {eligible.map((m) => (
                  <option key={m.id} value={m.model_id}>
                    {m.display_name}
                  </option>
                ))}
              </Select>
            </label>
          );
        })}
      </div>
    </Section>
  );
}

function routeEffort(effort: unknown): string {
  if (Array.isArray(effort))
    return effort.filter((e): e is string => typeof e === "string").join(" → ");
  return typeof effort === "string" ? effort : "–";
}

function TaskTable({
  draft,
  policy,
  manage,
  update,
}: {
  draft: Draft;
  policy: RoutingPolicy;
  manage: boolean;
  update: (patch: Partial<Draft>) => void;
}) {
  const table = policy.effective.table;
  const rows = Object.entries(table).sort(([a], [b]) => a.localeCompare(b));
  const setOverride = (task: string, patch: Partial<Draft["task_overrides"][string]>) => {
    const current = draft.task_overrides[task] ?? { tier: null, effort: null, pinned: false };
    update({ task_overrides: { ...draft.task_overrides, [task]: { ...current, ...patch } } });
  };
  return (
    <Section
      title="Routing by kind of work"
      description="The effective tier and effort for each task type, and your overrides. Pinned tasks never escalate or downgrade."
    >
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="border-b border-border text-left text-xs text-muted-foreground">
            <tr>
              <th scope="col" className="px-3 py-2 font-medium">
                Task type
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Default
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Tier override
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Effort override
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Pinned
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map(([task, route]) => {
              const o = draft.task_overrides[task];
              const overridden = Boolean(o?.tier ?? o?.effort ?? o?.pinned);
              return (
                <tr key={task} className={cn(overridden && "bg-accent-soft/50")}>
                  <th scope="row" className="px-3 py-1.5 text-left font-normal">
                    {humanize(task)}
                    <span className="block text-xs text-muted-foreground">
                      {humanize(route.role)}
                    </span>
                  </th>
                  <td className="px-3 py-1.5 whitespace-nowrap text-muted-foreground">
                    {tierLabel(route.tier)}, {routeEffort(route.effort)}
                  </td>
                  <td className="px-3 py-1.5">
                    <Select
                      aria-label={`Tier for ${humanize(task)}`}
                      className="h-8 w-auto py-0 text-xs"
                      disabled={!manage}
                      value={o?.tier ?? ""}
                      onChange={(e) => {
                        setOverride(task, {
                          tier: e.target.value === "" ? null : (e.target.value as Tier),
                        });
                      }}
                    >
                      <option value="">Default</option>
                      {TIERS.map((t) => (
                        <option key={t} value={t}>
                          {tierLabel(t)}
                        </option>
                      ))}
                    </Select>
                  </td>
                  <td className="px-3 py-1.5">
                    <Select
                      aria-label={`Effort for ${humanize(task)}`}
                      className="h-8 w-auto py-0 text-xs"
                      disabled={!manage}
                      value={o?.effort ?? ""}
                      onChange={(e) => {
                        setOverride(task, {
                          effort:
                            e.target.value === "" ? null : (e.target.value as Draft["max_effort"]),
                        });
                      }}
                    >
                      <option value="">Default</option>
                      {EFFORTS.map((x) => (
                        <option key={x} value={x}>
                          {humanize(x)}
                        </option>
                      ))}
                    </Select>
                  </td>
                  <td className="px-3 py-1.5">
                    <input
                      type="checkbox"
                      aria-label={`Pin ${humanize(task)}`}
                      className="size-4 accent-[#2563EB]"
                      disabled={!manage}
                      checked={o?.pinned ?? false}
                      onChange={(e) => {
                        setOverride(task, { pinned: e.target.checked });
                      }}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Section>
  );
}

const NEEDS = ["tools", "structured_output", "strict_tools", "vision", "pdf"] as const;

function Simulator({
  orgId,
  taskTypes,
  dirty,
}: {
  orgId: string;
  taskTypes: string[];
  dirty: boolean;
}) {
  const simulate = useSimulate(orgId);
  const [form, setForm] = useState({
    task: taskTypes.includes("implement_backend") ? "implement_backend" : (taskTypes[0] ?? ""),
    complexity: "40",
    context: "20000",
    attempt: "1",
    remaining: "",
    needs: new Set<string>(["tools"]),
  });
  if (simulate.available === "missing") {
    return (
      <Section title="Try the router">
        <WaitingOnBackend
          compact
          operation="POST /api/v1/orgs/{org_id}/routing-policy/simulate"
          feature="Routing simulation"
          phase="P2"
        />
      </Section>
    );
  }
  const run = () => {
    const body: SimulateIn = {
      task_type: form.task,
      complexity_score: Number(form.complexity) || 0,
      context_tokens: Number(form.context) || 0,
      attempt_no: Number(form.attempt) || 1,
      budget_remaining_usd: form.remaining.trim() === "" ? null : form.remaining.trim(),
      budgets_enforced: true,
      budget_policy: "stop",
      failure: null,
      requires: Object.fromEntries(NEEDS.map((n) => [n, form.needs.has(n)])) as NonNullable<
        SimulateIn["requires"]
      >,
    };
    simulate.mutation.mutate(body, {
      onError: (error) => {
        toast.error("Could not run the simulation", error);
      },
    });
  };
  return (
    <Section
      title="Try the router"
      description={`Shows which model a task would get and why the others would not. Nothing is called or charged.${dirty ? " This uses the saved policy; save your changes to try them." : ""}`}
    >
      <form
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6"
        onSubmit={(event) => {
          event.preventDefault();
          run();
        }}
      >
        <label className="space-y-1 text-sm lg:col-span-2">
          <span className="block font-medium">Task type</span>
          <Select
            value={form.task}
            onChange={(e) => {
              setForm({ ...form, task: e.target.value });
            }}
          >
            {taskTypes.map((t) => (
              <option key={t} value={t}>
                {humanize(t)}
              </option>
            ))}
          </Select>
        </label>
        <label className="space-y-1 text-sm">
          <span className="block font-medium">Complexity (0–100)</span>
          <Input
            inputMode="numeric"
            value={form.complexity}
            onChange={(e) => {
              setForm({ ...form, complexity: e.target.value });
            }}
          />
        </label>
        <label className="space-y-1 text-sm">
          <span className="block font-medium">Context tokens</span>
          <Input
            inputMode="numeric"
            value={form.context}
            onChange={(e) => {
              setForm({ ...form, context: e.target.value });
            }}
          />
        </label>
        <label className="space-y-1 text-sm">
          <span className="block font-medium">Attempt</span>
          <Select
            value={form.attempt}
            onChange={(e) => {
              setForm({ ...form, attempt: e.target.value });
            }}
          >
            {["1", "2", "3"].map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </Select>
        </label>
        <label className="space-y-1 text-sm">
          <span className="block font-medium">Budget left (USD)</span>
          <Input
            inputMode="decimal"
            placeholder="No limit"
            value={form.remaining}
            onChange={(e) => {
              setForm({ ...form, remaining: e.target.value });
            }}
          />
        </label>
        <fieldset className="flex flex-wrap items-center gap-3 text-sm sm:col-span-2 lg:col-span-5">
          <legend className="sr-only">Required capabilities</legend>
          {NEEDS.map((n) => (
            <label key={n} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                className="size-4 accent-[#2563EB]"
                checked={form.needs.has(n)}
                onChange={(e) => {
                  const needs = new Set(form.needs);
                  if (e.target.checked) needs.add(n);
                  else needs.delete(n);
                  setForm({ ...form, needs });
                }}
              />
              Needs {humanize(n).toLowerCase()}
            </label>
          ))}
        </fieldset>
        <div className="flex items-end">
          <Button type="submit" size="sm" disabled={simulate.mutation.isPending || !form.task}>
            <FlaskConical aria-hidden="true" className="size-4" /> Simulate
          </Button>
        </div>
      </form>
      {simulate.mutation.data ? <SimulationResult result={simulate.mutation.data} /> : null}
    </Section>
  );
}

function SimulationResult({ result }: { result: SimulateOut }) {
  const s = result.selected;
  return (
    <div className="space-y-3" aria-live="polite">
      {s ? (
        <div className="rounded-lg border border-success-fill/50 bg-success-fill/10 p-3 text-sm">
          <p className="font-medium">
            {s.model_id} at {tierLabel(s.tier)} tier{s.effort ? `, ${s.effort} effort` : ""}
          </p>
          <p className="text-muted-foreground">
            {s.routing_reason}. Up to {s.max_tokens.toLocaleString("en-US")} output tokens,
            estimated {formatUsd(s.estimated_cost_usd)} per call.
            {s.fallback_chain.length > 0 ? ` Falls back to ${s.fallback_chain.join(", ")}.` : ""}
          </p>
        </div>
      ) : (
        <ProblemAlert error={new Error(result.error ?? "No model qualifies for this task.")} />
      )}
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="border-b border-border text-left text-xs text-muted-foreground">
            <tr>
              <th scope="col" className="px-3 py-2 font-medium">
                Model
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Tier
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Eligible
              </th>
              <th scope="col" className="px-3 py-2 font-medium">
                Why
              </th>
              <th scope="col" className="px-3 py-2 text-right font-medium">
                Est. cost
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {result.candidates.map((c) => (
              <tr key={c.model_config_id}>
                <td className="px-3 py-1.5">{c.model_id}</td>
                <td className="px-3 py-1.5 whitespace-nowrap">{tierLabel(c.tier)}</td>
                <td className="px-3 py-1.5">
                  <StatusBadge
                    tone={c.eligible ? "ok" : "idle"}
                    label={c.eligible ? "Yes" : "No"}
                  />
                </td>
                <td className="px-3 py-1.5 text-muted-foreground">
                  {c.reasons.map(humanize).join(", ") || "–"}
                </td>
                <td className="tabular px-3 py-1.5 text-right">
                  {formatUsd(c.estimated_cost_usd)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Versions({ orgId, onRestore }: { orgId: string; onRestore: (rules: OrgRules) => void }) {
  const versions = useRoutingVersions(orgId, true);
  if (versions.available === "missing") return null;
  return (
    <Section
      title="History"
      description="Every saved version. Loading one into the editor does not change anything until you save."
    >
      {versions.query.isPending ? (
        <Skeleton className="h-20" />
      ) : versions.query.isError ? (
        <ProblemAlert error={versions.query.error} onRetry={() => void versions.query.refetch()} />
      ) : versions.query.data.items.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No saved versions yet; the platform defaults apply.
        </p>
      ) : (
        <ul className="divide-y divide-border rounded-lg border border-border">
          {versions.query.data.items.map((v) => (
            <li key={v.id} className="flex flex-wrap items-center gap-3 px-4 py-2 text-sm">
              <History aria-hidden="true" className="size-4 text-muted-foreground" />
              <span className="font-medium">Version {v.version}</span>
              {v.is_active ? <StatusBadge tone="ok" label="Active" /> : null}
              <span className="text-muted-foreground">{formatDateTime(v.created_at)}</span>
              {!v.is_active ? (
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto"
                  onClick={() => {
                    onRestore(v.rules);
                  }}
                >
                  Load into editor
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
