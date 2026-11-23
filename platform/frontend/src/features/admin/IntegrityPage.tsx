/**
 * Integrity checks of the deployed platform (09 SC-43, 11 §11 SM-07; backend P8 slice 13, P10
 * slice 9): the latest run of each check the worker makes once a day, its facts and its findings.
 * Platform admins only. Nothing here runs a check; the worker does, and this page reads the record.
 */
import { useQuery } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call } from "@/api/http";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Card } from "@/components/ui/field";
import {
  cell,
  CHECKS,
  findingColumns,
  type IntegrityCheck,
  summaryFacts,
} from "@/features/admin/integrity";
import { useSession } from "@/features/session/org-context";

const TONE: Partial<Record<string, Tone>> = { ok: "ok", findings: "fail", error: "warn" };
const LABEL: Partial<Record<string, string>> = {
  ok: "no findings",
  findings: "findings",
  error: "could not run",
};

export function IntegrityPage() {
  const { me } = useSession();
  const admin = me.user.is_platform_admin;
  const available = useEndpoint("GET /api/v1/admin/integrity");
  const checks = useQuery({
    queryKey: ["admin-integrity"],
    enabled: admin && canTry(available),
    queryFn: ({ signal }) => call(api.GET("/api/v1/admin/integrity", { signal })),
    refetchInterval: 300_000,
  });
  const byKind = new Map((checks.data?.items ?? []).map((c) => [c.kind, c]));
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
          <ShieldCheck aria-hidden="true" className="size-6 text-accent" />
          Integrity checks
        </h1>
        <p className="text-sm text-muted-foreground">
          What the worker checks once a day on this platform. Findings are also logged at error
          level for alerting.
        </p>
      </div>
      {!admin ? (
        <EmptyState title="Platform admins only" />
      ) : available === "missing" ? (
        <WaitingOnBackend
          operation="GET /api/v1/admin/integrity"
          feature="Integrity checks"
          phase="P8"
        />
      ) : checks.isPending ? (
        <Skeleton className="h-64" />
      ) : checks.isError ? (
        <ProblemAlert error={checks.error} onRetry={() => void checks.refetch()} />
      ) : (
        <ul className="space-y-4" aria-label="Integrity checks">
          {CHECKS.map(({ kind, title, detail }) => {
            const check = byKind.get(kind);
            return (
              <li key={kind} aria-label={title}>
                <Card className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-lg font-semibold">{title}</h2>
                    {check ? (
                      <StatusBadge
                        tone={TONE[check.status] ?? "idle"}
                        label={LABEL[check.status] ?? check.status}
                      />
                    ) : (
                      <StatusBadge tone="idle" label="not run yet" />
                    )}
                    <span className="flex-1" />
                    {check ? (
                      <span className="text-sm text-muted-foreground">
                        {new Date(check.finished_at).toLocaleString()}
                      </span>
                    ) : null}
                  </div>
                  <p className="text-sm text-muted-foreground">{detail}</p>
                  {check ? <Run check={check} /> : <NotRun kind={kind} />}
                </Card>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function NotRun({ kind }: { kind: string }) {
  return (
    <p className="text-sm text-muted-foreground">
      {kind === "audit_anchors"
        ? "Runs once the worker has an object store and the migration 0038 is applied."
        : "The worker runs it within an hour of starting, then daily."}
    </p>
  );
}

function Run({ check }: { check: IntegrityCheck }) {
  const findings = check.findings as Record<string, unknown>[];
  const columns = findingColumns(findings);
  const total = Number(check.summary.findings_total ?? findings.length);
  return (
    <>
      <ul className="list-disc space-y-1 pl-5 text-sm">
        {summaryFacts(check).map((fact) => (
          <li key={fact}>{fact}</li>
        ))}
      </ul>
      {findings.length > 0 ? (
        <div className="space-y-1">
          <p className="text-sm font-medium">
            {total > findings.length
              ? `The first ${String(findings.length)} of ${String(total)} findings`
              : `${String(findings.length)} finding${findings.length === 1 ? "" : "s"}`}
          </p>
          <div className="overflow-x-auto rounded-md border border-border">
            <table className="w-full text-left text-xs">
              <thead className="bg-muted/50 text-muted-foreground">
                <tr>
                  {columns.map((column) => (
                    <th key={column} className="px-3 py-1.5 font-medium">
                      {column}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {findings.map((finding, index) => (
                  <tr key={String(index)} className="border-t border-border">
                    {columns.map((column) => (
                      <td key={column} className="px-3 py-1.5 font-mono break-all">
                        {cell(finding[column])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}
    </>
  );
}
