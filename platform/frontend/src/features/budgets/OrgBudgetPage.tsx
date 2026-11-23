import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Save } from "lucide-react";
import { useState } from "react";

import { ApiProblem, api, call, type Schemas } from "@/api/http";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/field";
import { useOrgBudget } from "@/features/analytics/queries";
import { useSession } from "@/features/session/org-context";
import { formatDateTime } from "@/lib/format";
import { formatUsd, percentOf } from "@/lib/money";
import { cn } from "@/lib/utils";

type Budget = Schemas["BudgetOut"];
type BudgetIn = Schemas["OrgBudgetIn"];

const POLICY: Record<Budget["policy"], { label: string; detail: string }> = {
  stop: { label: "Stop", detail: "Runs stop when the budget is used up." },
  pause_for_approval: {
    label: "Pause for approval",
    detail: "Runs pause and a maintainer decides whether to add money.",
  },
  downgrade_tier: {
    label: "Use cheaper models",
    detail: "Work that allows it moves to a lower tier; the rest stops.",
  },
};

/** `/settings/budget`: the organization's AI budget (13 §2.21). Owners edit it. */
export function OrgBudgetPage() {
  const { org } = useSession();
  const orgId = org?.id ?? "";
  const budget = useOrgBudget(orgId);
  const owner = org?.role === "owner";
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold md:text-[1.75rem]">Organization budget</h1>
        <p className="text-sm text-muted-foreground">
          A ceiling on AI spend across every project. Project budgets apply inside it.
          {owner ? "" : " Only organization owners can change it."}
        </p>
      </div>
      {budget.available === "missing" ? (
        <WaitingOnBackend
          operation="GET /api/v1/orgs/{org_id}/budget"
          feature="The organization budget"
          phase="P2"
        />
      ) : budget.isPending ? (
        <Skeleton className="h-64" />
      ) : budget.isError ? (
        <ProblemAlert error={budget.error} onRetry={() => void budget.refetch()} />
      ) : (
        <>
          <Summary budget={budget.data} />
          {owner ? (
            <Editor key={budget.data.updated_at} orgId={orgId} budget={budget.data} />
          ) : null}
        </>
      )}
    </div>
  );
}

function Summary({ budget: b }: { budget: Budget }) {
  const used = percentOf(b.spent_usd, b.limit_usd);
  const warn = used !== null && used >= b.warn_threshold_pct;
  return (
    <section
      aria-label="Current budget"
      className="space-y-4 rounded-xl border border-border bg-card p-5"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          {b.period === "monthly"
            ? `This month${b.period_start ? ` (since ${formatDateTime(b.period_start)})` : ""}`
            : "Lifetime"}
        </p>
        {b.exhausted_at ? (
          <StatusBadge tone="fail" label={`Used up ${formatDateTime(b.exhausted_at)}`} />
        ) : warn ? (
          <StatusBadge tone="warn" label={`Over ${String(b.warn_threshold_pct)}%`} />
        ) : null}
      </div>
      <p className="text-3xl font-semibold tracking-tight">
        {formatUsd(b.spent_usd)}
        <span className="text-base font-normal text-muted-foreground">
          {b.limit_usd === null ? " spent, no limit" : ` of ${formatUsd(b.limit_usd)}`}
        </span>
      </p>
      {used !== null ? (
        <div
          role="progressbar"
          aria-label="Budget used"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={used}
          className="h-2 overflow-hidden rounded-full bg-muted"
        >
          <div
            className={cn(
              "h-full rounded-full",
              b.exhausted_at ? "bg-danger-fill" : warn ? "bg-warning-fill" : "bg-accent",
            )}
            style={{ width: `${String(used)}%` }}
          />
        </div>
      ) : null}
      <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-muted-foreground">Reserved by running calls</dt>
          <dd className="tabular font-medium">{formatUsd(b.reserved_usd)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Remaining</dt>
          <dd className="tabular font-medium">
            {b.remaining_usd === null ? "–" : formatUsd(b.remaining_usd)}
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">When used up</dt>
          <dd className="font-medium">{POLICY[b.policy].label}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Warn at</dt>
          <dd className="tabular font-medium">{b.warn_threshold_pct}%</dd>
        </div>
      </dl>
    </section>
  );
}

function Editor({ orgId, budget: b }: { orgId: string; budget: Budget }) {
  const client = useQueryClient();
  const [limit, setLimit] = useState(b.limit_usd ?? "");
  const [policy, setPolicy] = useState<Budget["policy"]>(b.policy);
  const [warn, setWarn] = useState(String(b.warn_threshold_pct));
  const save = useMutation({
    mutationFn: (body: BudgetIn) =>
      call(api.PUT("/api/v1/orgs/{org_id}/budget", { params: { path: { org_id: orgId } }, body })),
    onSuccess: (updated) => {
      client.setQueryData(["org", orgId, "budget"], updated);
      void client.invalidateQueries({ queryKey: ["org", orgId, "budget"] });
      toast.ok("Budget saved");
    },
    onError: (error) => {
      toast.error("Could not save the budget", error);
    },
  });
  const fields = save.error instanceof ApiProblem ? save.error.fieldErrors() : {};
  const limitProblem =
    limit.trim() !== "" && !(Number(limit) >= 0)
      ? "Enter an amount, or leave it empty for no limit"
      : undefined;
  const warnNumber = Number(warn);
  const warnProblem =
    !Number.isInteger(warnNumber) || warnNumber < 1 || warnNumber > 100
      ? "A whole number from 1 to 100"
      : undefined;

  return (
    <form
      className="space-y-4 rounded-xl border border-border bg-card p-5"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (limitProblem ?? warnProblem) return;
        // Send only what changed; an empty limit clears it.
        const body: BudgetIn = {};
        const nextLimit = limit.trim() === "" ? null : limit.trim();
        const sameLimit =
          nextLimit === null
            ? b.limit_usd === null
            : b.limit_usd !== null && Number(nextLimit) === Number(b.limit_usd);
        if (!sameLimit) body.limit_usd = nextLimit;
        if (policy !== b.policy) body.policy = policy;
        if (warnNumber !== b.warn_threshold_pct) body.warn_threshold_pct = warnNumber;
        if (Object.keys(body).length === 0) {
          toast.info("Nothing to save");
          return;
        }
        save.mutate(body);
      }}
    >
      <h2 className="font-semibold">Change the budget</h2>
      <Field
        label="Limit in USD"
        error={fields.limit_usd ?? limitProblem}
        hint={`Leave empty for no limit. Applies ${b.period === "monthly" ? "per month" : "for the lifetime of the organization"}.`}
      >
        {(props) => (
          <Input
            {...props}
            inputMode="decimal"
            value={limit}
            placeholder="No limit"
            onChange={(e) => {
              setLimit(e.target.value);
            }}
          />
        )}
      </Field>
      <Field label="When the budget is used up" error={fields.policy} hint={POLICY[policy].detail}>
        {(props) => (
          <Select
            {...props}
            value={policy}
            onChange={(e) => {
              setPolicy(e.target.value as Budget["policy"]);
            }}
          >
            {(Object.keys(POLICY) as Budget["policy"][]).map((p) => (
              <option key={p} value={p}>
                {POLICY[p].label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="Warn at (% of the limit)" error={fields.warn_threshold_pct ?? warnProblem}>
        {(props) => (
          <Input
            {...props}
            inputMode="numeric"
            className="w-28"
            value={warn}
            onChange={(e) => {
              setWarn(e.target.value);
            }}
          />
        )}
      </Field>
      <Button type="submit" size="sm" disabled={save.isPending}>
        <Save aria-hidden="true" className="size-4" /> Save budget
      </Button>
    </form>
  );
}
