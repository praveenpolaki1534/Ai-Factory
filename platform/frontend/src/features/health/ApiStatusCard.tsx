import { useQuery } from "@tanstack/react-query";

import { getHealth, getReadiness, type Readiness } from "@/api/health";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const REFRESH_MS = 15_000;

type Tone = "pending" | "ok" | "fail";

/**
 * Live API status. Every state shown comes from a real response; nothing is assumed or simulated
 * (FR-UI-12).
 */
export function ApiStatusCard() {
  const health = useQuery({
    queryKey: ["healthz"],
    queryFn: ({ signal }) => getHealth(signal),
    refetchInterval: REFRESH_MS,
    retry: false,
  });
  const readiness = useQuery({
    queryKey: ["readyz"],
    queryFn: ({ signal }) => getReadiness(signal),
    refetchInterval: REFRESH_MS,
    retry: false,
  });

  const refreshing = health.isFetching || readiness.isFetching;
  const lastChecked = Math.max(health.dataUpdatedAt, health.errorUpdatedAt);

  return (
    <section
      aria-labelledby="api-status-title"
      className="w-full max-w-xl rounded-lg border border-border bg-card p-6 text-card-foreground shadow-sm"
    >
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 id="api-status-title" className="text-lg font-semibold">
            API status
          </h2>
          <p className="text-sm text-muted-foreground">
            {lastChecked > 0
              ? `Last checked ${new Date(lastChecked).toLocaleTimeString()}`
              : "Not checked yet"}
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={refreshing}
          onClick={() => {
            void health.refetch();
            void readiness.refetch();
          }}
        >
          {refreshing ? "Checking…" : "Check again"}
        </Button>
      </div>

      <dl className="mt-4 space-y-3" aria-live="polite">
        <StatusRow
          label="Liveness"
          tone={health.isPending ? "pending" : health.isError ? "fail" : "ok"}
          value={
            health.isPending
              ? "Checking…"
              : health.isError
                ? `API unreachable: ${health.error.message}`
                : `Up · ${health.data.service} v${health.data.version}`
          }
        />
        <StatusRow
          label="Readiness"
          tone={
            readiness.isPending
              ? "pending"
              : readiness.isError || readiness.data.status !== "ready"
                ? "fail"
                : "ok"
          }
          value={
            readiness.isPending
              ? "Checking…"
              : readiness.isError
                ? `Unknown: ${readiness.error.message}`
                : readiness.data.status === "ready"
                  ? "Ready"
                  : "Not ready"
          }
        />
      </dl>

      {readiness.data ? <ReadinessChecks readiness={readiness.data} /> : null}
    </section>
  );
}

function StatusRow({ label, tone, value }: { label: string; tone: Tone; value: string }) {
  return (
    <div className="flex items-center gap-3">
      <span
        aria-hidden="true"
        className={cn(
          "size-2.5 shrink-0 rounded-full",
          tone === "ok" && "bg-success",
          tone === "fail" && "bg-destructive",
          tone === "pending" && "animate-pulse bg-muted-foreground",
        )}
      />
      <dt className="w-24 shrink-0 text-sm font-medium">{label}</dt>
      <dd className="text-sm break-words">{value}</dd>
    </div>
  );
}

function ReadinessChecks({ readiness }: { readiness: Readiness }) {
  const entries = Object.entries(readiness.checks);
  if (entries.length === 0) {
    return null;
  }
  return (
    <ul
      className="mt-4 space-y-1 border-t border-border pt-4 text-sm"
      aria-label="Readiness checks"
    >
      {entries.map(([name, check]) => (
        <li key={name} className="flex justify-between gap-4">
          <span className="font-mono">{name}</span>
          <span className={check.status === "ok" ? "text-success" : "text-destructive"}>
            {check.status === "ok" ? "ok" : `fail${check.detail ? `: ${check.detail}` : ""}`}
          </span>
        </li>
      ))}
    </ul>
  );
}
