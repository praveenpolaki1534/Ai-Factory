/**
 * Settings → Models (06 §5, §8.3; 13 §2.22, §2.26). The registry the router chooses from: tiers,
 * list prices per million tokens and their verification status, and the on/off switch.
 *
 * Organization admins manage their own models. Platform models are read-only for them; a platform
 * admin manages those through the /admin routes. Verifying pricing is an explicit act: the admin
 * enters the prices from the provider's pricing page, gives its URL and confirms.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck } from "lucide-react";
import { type SubmitEvent, useId, useState } from "react";

import { api, ApiProblem, call, type Schemas } from "@/api/http";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input } from "@/components/ui/field";
import { useSession } from "@/features/session/org-context";
import { canManage } from "@/features/session/queries";
import { formatUsd } from "@/lib/money";

type Model = Schemas["ModelOut"];
type PriceName = "input" | "output" | "cache_read" | "cache_write_5m" | "cache_write_1h";

const PRICE_LABELS: Record<PriceName, string> = {
  input: "Input",
  output: "Output",
  cache_read: "Cache read",
  cache_write_5m: "Cache write (5 min)",
  cache_write_1h: "Cache write (1 hour)",
};
const PRICE_NAMES = Object.keys(PRICE_LABELS) as PriceName[];

const TIER_LABELS: Record<string, string> = {
  t1_light: "Light",
  t2_balanced: "Balanced",
  t3_reasoning: "Reasoning",
};

const PRICING: Record<Model["pricing_status"], { tone: Tone; label: string }> = {
  verified: { tone: "ok", label: "Verified" },
  stale: { tone: "warn", label: "Stale: re-verify" },
  unverified: { tone: "idle", label: "Unverified" },
};

function modelsKey(orgId: string) {
  return ["models", orgId] as const;
}

export function ModelsPage() {
  const { org, me } = useSession();
  const orgId = org?.id ?? "";
  const orgAdmin = canManage(org?.role);
  const platformAdmin = me.user.is_platform_admin;
  const client = useQueryClient();
  const [verifying, setVerifying] = useState<Model | null>(null);
  const models = useQuery({
    queryKey: modelsKey(orgId),
    enabled: Boolean(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/models", { params: { path: { org_id: orgId } }, signal }),
      ),
  });
  const canEdit = (model: Model) => (model.scope === "platform" ? platformAdmin : orgAdmin);
  const toggle = useMutation({
    mutationFn: (model: Model) => {
      const body = { enabled: !model.enabled };
      return model.scope === "platform"
        ? call(
            api.PATCH("/api/v1/admin/models/{model_config_id}", {
              params: { path: { model_config_id: model.id } },
              body,
            }),
          )
        : call(
            api.PATCH("/api/v1/orgs/{org_id}/models/{model_config_id}", {
              params: { path: { org_id: orgId, model_config_id: model.id } },
              body,
            }),
          );
    },
    onSettled: () => client.invalidateQueries({ queryKey: modelsKey(orgId) }),
  });

  return (
    <div className="max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold md:text-[1.75rem]">Models</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          The models routing can choose from, with list prices per million tokens. A model whose
          pricing is unverified is not used while budgets are enforced; verify its prices against
          the provider&apos;s pricing page first.
        </p>
      </div>
      {toggle.error ? <ProblemAlert error={toggle.error} /> : null}
      {verifying ? (
        <VerifyPricingForm
          key={verifying.id}
          orgId={orgId}
          model={verifying}
          onDone={async () => {
            setVerifying(null);
            await client.invalidateQueries({ queryKey: modelsKey(orgId) });
          }}
          onCancel={() => {
            setVerifying(null);
          }}
        />
      ) : null}
      {models.isPending ? (
        <Skeleton className="h-48" />
      ) : models.isError ? (
        <ProblemAlert error={models.error} onRetry={() => void models.refetch()} />
      ) : models.data.items.length === 0 ? (
        <EmptyState title="No models yet">
          The platform registry is empty. An operator runs <code>just seed</code> to load the
          default models.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-left text-sm">
            <thead className="bg-muted/50 text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Model</th>
                <th className="px-3 py-2 font-medium">Tier</th>
                <th className="px-3 py-2 text-right font-medium">Input</th>
                <th className="px-3 py-2 text-right font-medium">Output</th>
                <th className="px-3 py-2 text-right font-medium">Cache read</th>
                <th className="px-3 py-2 font-medium">Pricing</th>
                <th className="px-3 py-2 font-medium">Enabled</th>
                <th className="px-3 py-2" aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {models.data.items.map((model) => {
                const status = PRICING[model.pricing_status];
                const editable = canEdit(model);
                return (
                  <tr key={model.id} className="border-t border-border align-top">
                    <td className="px-3 py-2">
                      <div className="font-medium">{model.display_name}</div>
                      <div className="font-mono text-xs text-muted-foreground">
                        {model.model_id} · {model.provider.name}
                        {model.scope === "platform" ? " · platform" : ""}
                      </div>
                    </td>
                    <td className="px-3 py-2">
                      {model.tier_eligibility.map((t) => TIER_LABELS[t] ?? t).join(", ")}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {formatUsd(model.prices.input)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {formatUsd(model.prices.output)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {formatUsd(model.prices.cache_read)}
                    </td>
                    <td className="px-3 py-2">
                      <StatusBadge tone={status.tone} label={status.label} />
                      {model.pricing_verified_at ? (
                        <div className="mt-1 text-xs text-muted-foreground">
                          {new Date(model.pricing_verified_at).toLocaleDateString()}
                        </div>
                      ) : null}
                    </td>
                    <td className="px-3 py-2">
                      {editable ? (
                        <button
                          type="button"
                          role="switch"
                          aria-checked={model.enabled}
                          aria-label={`Enable ${model.display_name}`}
                          disabled={toggle.isPending}
                          onClick={() => {
                            toggle.mutate(model);
                          }}
                          className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border transition-colors before:absolute before:-inset-x-1 before:-inset-y-2.5 before:content-[""] disabled:opacity-50 ${
                            model.enabled ? "bg-primary" : "bg-muted"
                          }`}
                        >
                          <span
                            aria-hidden="true"
                            className={`inline-block size-4 rounded-full bg-background shadow transition-transform ${
                              model.enabled ? "translate-x-4" : "translate-x-0.5"
                            }`}
                          />
                        </button>
                      ) : (
                        <span>{model.enabled ? "On" : "Off"}</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right">
                      {editable ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={`Verify pricing of ${model.display_name}`}
                          onClick={() => {
                            setVerifying(model);
                          }}
                        >
                          <BadgeCheck aria-hidden="true" className="size-4" />
                          Verify pricing
                        </Button>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {!platformAdmin ? (
        <p className="text-sm text-muted-foreground">
          Platform models are managed by the platform operator.
        </p>
      ) : null}
    </div>
  );
}

function VerifyPricingForm({
  orgId,
  model,
  onDone,
  onCancel,
}: {
  orgId: string;
  model: Model;
  onDone: () => Promise<void>;
  onCancel: () => void;
}) {
  const headingId = useId();
  const [sourceUrl, setSourceUrl] = useState(model.pricing_source_url ?? "");
  const [prices, setPrices] = useState<Record<PriceName, string>>(() => {
    const initial = {} as Record<PriceName, string>;
    for (const name of PRICE_NAMES) initial[name] = model.prices[name] ?? "";
    return initial;
  });
  const [confirmed, setConfirmed] = useState(false);
  const verify = useMutation({
    mutationFn: () => {
      const body = {
        source_url: sourceUrl.trim(),
        confirm: true as const,
        prices: Object.fromEntries(
          PRICE_NAMES.map((name) => [
            name,
            prices[name].trim() === "" ? null : prices[name].trim(),
          ]),
        ),
      };
      return model.scope === "platform"
        ? call(
            api.POST("/api/v1/admin/models/{model_config_id}/verify-pricing", {
              params: { path: { model_config_id: model.id } },
              body,
            }),
          )
        : call(
            api.POST("/api/v1/orgs/{org_id}/models/{model_config_id}/verify-pricing", {
              params: { path: { org_id: orgId, model_config_id: model.id } },
              body,
            }),
          );
    },
    onSuccess: onDone,
  });
  const fields = verify.error instanceof ApiProblem ? verify.error.fieldErrors() : {};
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    verify.mutate();
  };

  return (
    <Card className="space-y-4 border-primary">
      <div>
        <h2 id={headingId} className="text-lg font-semibold">
          Verify pricing: {model.display_name}
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Copy the current list prices (USD per million tokens) from the provider&apos;s pricing
          page.
          {model.price_derived.length
            ? ` Some seeded prices were derived, not published: ${model.price_derived
                .map((n) => PRICE_LABELS[n as PriceName])
                .join(", ")}. Check them in particular.`
            : ""}
        </p>
      </div>
      <form className="space-y-4" aria-labelledby={headingId} onSubmit={onSubmit} noValidate>
        {verify.error && !Object.keys(fields).length ? <ProblemAlert error={verify.error} /> : null}
        <Field label="Pricing page URL" error={fields.source_url}>
          {(props) => (
            <Input
              {...props}
              type="url"
              placeholder="https://"
              value={sourceUrl}
              onChange={(e) => {
                setSourceUrl(e.target.value);
              }}
            />
          )}
        </Field>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-5">
          {PRICE_NAMES.map((name) => (
            <Field key={name} label={PRICE_LABELS[name]} error={fields[name]}>
              {(props) => (
                <Input
                  {...props}
                  inputMode="decimal"
                  value={prices[name]}
                  onChange={(e) => {
                    setPrices({ ...prices, [name]: e.target.value });
                  }}
                />
              )}
            </Field>
          ))}
        </div>
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={confirmed}
            onChange={(e) => {
              setConfirmed(e.target.checked);
            }}
          />
          I checked these prices against the pricing page above.
        </label>
        <div className="flex gap-2">
          <Button type="submit" disabled={!confirmed || !sourceUrl.trim() || verify.isPending}>
            <BadgeCheck aria-hidden="true" className="size-4" />
            {verify.isPending ? "Saving…" : "Mark as verified"}
          </Button>
          <Button variant="outline" onClick={onCancel}>
            Cancel
          </Button>
        </div>
      </form>
    </Card>
  );
}
