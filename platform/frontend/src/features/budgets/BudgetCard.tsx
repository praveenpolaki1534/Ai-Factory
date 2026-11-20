/**
 * The project budget (13 §2.21, 07 §7): what the project has spent on AI calls, what is reserved
 * for calls in flight, the limit, and what happens when it is reached. Project maintainers can
 * change the limit and the policy; a limit cannot go below what is already spent.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil } from "lucide-react";
import { type SubmitEvent, useId, useState } from "react";

import { api, ApiProblem, call, type Schemas } from "@/api/http";
import { ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select } from "@/components/ui/field";
import { formatUsd, percentOf } from "@/lib/money";
import { cn } from "@/lib/utils";

type Budget = Schemas["BudgetOut"];
type Policy = Budget["policy"];

const POLICIES: Record<Policy, { label: string; help: string }> = {
  pause_for_approval: {
    label: "Pause and ask",
    help: "Work stops and waits for someone to approve more budget.",
  },
  stop: { label: "Stop", help: "Work that would go over the limit is not started." },
  downgrade_tier: {
    label: "Use cheaper models",
    help: "Routine tasks move to a cheaper model tier; tasks that need the best model pause.",
  },
};

function budgetKey(projectId: string) {
  return ["budget", projectId] as const;
}

export function BudgetCard({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const [editing, setEditing] = useState(false);
  const budget = useQuery({
    queryKey: budgetKey(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/budget", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
  });

  if (budget.isPending) return <Skeleton className="h-28" />;
  if (budget.isError)
    return <ProblemAlert error={budget.error} onRetry={() => void budget.refetch()} />;
  const b = budget.data;
  const pct = percentOf(b.spent_usd, b.limit_usd);
  const tone = b.exhausted_at
    ? "fail"
    : pct !== null && pct >= b.warn_threshold_pct
      ? "warn"
      : "ok";

  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">AI budget</h2>
        <div className="flex items-center gap-2">
          <StatusBadge
            tone={tone}
            label={b.exhausted_at ? "Limit reached" : POLICIES[b.policy].label}
          />
          {canEdit && !editing ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setEditing(true);
              }}
            >
              <Pencil aria-hidden="true" className="size-4" />
              Edit
            </Button>
          ) : null}
        </div>
      </div>
      <p className="text-sm">
        <span className="text-2xl font-semibold tabular-nums">{formatUsd(b.spent_usd)}</span>{" "}
        <span className="text-muted-foreground">
          spent of {b.limit_usd === null ? "no limit" : formatUsd(b.limit_usd)}
          {b.reserved_usd !== "0.000000"
            ? ` · ${formatUsd(b.reserved_usd)} reserved for calls in progress`
            : ""}
        </span>
      </p>
      {pct !== null ? (
        <div
          role="progressbar"
          aria-label="Budget used"
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
          className="h-2 overflow-hidden rounded-full bg-muted"
        >
          <div
            className={cn(
              "h-full rounded-full",
              tone === "fail" ? "bg-destructive" : tone === "warn" ? "bg-amber-500" : "bg-primary",
            )}
            style={{ width: `${String(pct)}%` }}
          />
        </div>
      ) : null}
      <p className="text-sm text-muted-foreground">
        When the limit is reached: {POLICIES[b.policy].help} A warning is sent at{" "}
        {b.warn_threshold_pct}%.
      </p>
      {editing ? (
        <BudgetForm
          key={b.updated_at}
          projectId={projectId}
          budget={b}
          onDone={() => {
            setEditing(false);
          }}
        />
      ) : null}
    </Card>
  );
}

function BudgetForm({
  projectId,
  budget,
  onDone,
}: {
  projectId: string;
  budget: Budget;
  onDone: () => void;
}) {
  const client = useQueryClient();
  const headingId = useId();
  const [limit, setLimit] = useState(budget.limit_usd ?? "");
  const [policy, setPolicy] = useState<Policy>(budget.policy);
  const [warnAt, setWarnAt] = useState(String(budget.warn_threshold_pct));
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/v1/projects/{project_id}/budget", {
          params: { path: { project_id: projectId } },
          body: {
            limit_usd: limit.trim() === "" ? null : limit.trim(),
            policy,
            warn_threshold_pct: Number(warnAt),
          },
        }),
      ),
    onSuccess: async (saved) => {
      client.setQueryData(budgetKey(projectId), saved);
      await client.invalidateQueries({ queryKey: budgetKey(projectId) });
      onDone();
    },
  });
  const fields = save.error instanceof ApiProblem ? save.error.fieldErrors() : {};
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    save.mutate();
  };

  return (
    <form
      className="space-y-3 border-t border-border pt-3"
      aria-labelledby={headingId}
      onSubmit={onSubmit}
      noValidate
    >
      <h3 id={headingId} className="text-sm font-medium">
        Change the budget
      </h3>
      {save.error && !Object.keys(fields).length ? <ProblemAlert error={save.error} /> : null}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <Field
          label="Limit (USD)"
          error={fields.limit_usd}
          hint={`Empty for no limit. Spent so far: ${formatUsd(budget.spent_usd)}.`}
        >
          {(props) => (
            <Input
              {...props}
              inputMode="decimal"
              value={limit}
              onChange={(e) => {
                setLimit(e.target.value);
              }}
            />
          )}
        </Field>
        <Field label="When the limit is reached" error={fields.policy}>
          {(props) => (
            <Select
              {...props}
              value={policy}
              onChange={(e) => {
                setPolicy(e.target.value as Policy);
              }}
            >
              {(Object.keys(POLICIES) as Policy[]).map((p) => (
                <option key={p} value={p}>
                  {POLICIES[p].label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Warn at (%)" error={fields.warn_threshold_pct}>
          {(props) => (
            <Input
              {...props}
              inputMode="numeric"
              value={warnAt}
              onChange={(e) => {
                setWarnAt(e.target.value);
              }}
            />
          )}
        </Field>
      </div>
      <div className="flex gap-2">
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? "Saving…" : "Save budget"}
        </Button>
        <Button variant="outline" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
