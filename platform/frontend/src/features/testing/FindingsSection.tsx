import { useState } from "react";
import { Link } from "react-router";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { Select } from "@/components/ui/field";
import {
  type Finding,
  FINDINGS_OP,
  findingStatusTone,
  location,
  severityTone,
  SOURCE_FILTERS,
  sourceLabel,
  taskDetailUrl,
  useFindings,
} from "@/features/testing/findings";

/**
 * What the latest run's reviews and gates found, the most severe first (the API's order), with
 * where it is, who reported it, the fix the reviewer suggested and whether it is still open.
 */
export function FindingsSection({ projectId }: { projectId: string }) {
  const [severity, setSeverity] = useState("all");
  const [source, setSource] = useState("all");
  const findings = useFindings(projectId, {
    severity: severity === "all" ? null : severity,
    source: source === "all" ? null : source,
  });
  const filtered = severity !== "all" || source !== "all";
  const data = findings.query.data;
  return (
    <section aria-label="Findings" className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">Findings</h2>
          <p className="text-sm text-muted-foreground">
            What the reviews and gates of the latest run reported, the most severe first.
          </p>
        </div>
        {findings.available === "missing" ? null : (
          <div className="flex flex-wrap gap-2">
            <label className="flex items-center gap-1.5 text-sm">
              <span className="text-muted-foreground">Severity</span>
              <Select
                className="w-auto"
                value={severity}
                onChange={(e) => {
                  setSeverity(e.target.value);
                }}
              >
                <option value="all">Any severity</option>
                <option value="error">Errors</option>
                <option value="warning">Warnings</option>
                <option value="info">Info</option>
              </Select>
            </label>
            <label className="flex items-center gap-1.5 text-sm">
              <span className="text-muted-foreground">Source</span>
              <Select
                className="w-auto"
                value={source}
                onChange={(e) => {
                  setSource(e.target.value);
                }}
              >
                {SOURCE_FILTERS.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.label}
                  </option>
                ))}
              </Select>
            </label>
          </div>
        )}
      </div>
      {findings.available === "missing" ? (
        <WaitingOnBackend compact operation={FINDINGS_OP} feature="Findings" phase="P8" />
      ) : findings.query.isPending ? (
        <Skeleton className="h-24" />
      ) : findings.query.isError ? (
        <ProblemAlert error={findings.query.error} onRetry={() => void findings.query.refetch()} />
      ) : !data || data.items.length === 0 ? (
        filtered ? (
          <p className="text-sm text-muted-foreground">No finding matches these filters.</p>
        ) : (
          <EmptyState title="No findings">
            The reviews and gates of the latest run reported nothing, or none has run yet.
          </EmptyState>
        )
      ) : (
        <>
          <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
            {data.items.map((finding) => (
              <FindingRow key={finding.id} projectId={projectId} finding={finding} />
            ))}
          </ul>
          {data.next_cursor ? (
            <p className="text-xs text-muted-foreground">
              Showing the first {data.items.length} findings; narrow the filters to see the rest.
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}

export function FindingRow({ projectId, finding }: { projectId: string; finding: Finding }) {
  const severity = severityTone(finding.severity);
  const status = findingStatusTone(finding.status);
  const where = location(finding.file, finding.line);
  const quote = typeof finding.extra?.quote === "string" ? finding.extra.quote : null;
  return (
    <li className="space-y-1.5 px-4 py-3 text-sm">
      <p className="flex flex-wrap items-center gap-2">
        <StatusBadge {...severity} />
        {status ? <StatusBadge {...status} /> : null}
        <span className="text-xs text-muted-foreground capitalize">
          {sourceLabel(finding.source)}
        </span>
        {finding.category ? (
          <span className="rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
            {finding.category.replace(/_/g, " ")}
          </span>
        ) : null}
        {finding.confidence ? (
          <span className="text-xs text-muted-foreground">{finding.confidence} confidence</span>
        ) : null}
      </p>
      <p className="break-words">{finding.summary}</p>
      {where ? <p className="font-mono text-xs break-all text-muted-foreground">{where}</p> : null}
      {quote ? (
        <pre className="ide-scroll max-h-32 overflow-auto rounded bg-ide-bg p-2 font-mono text-xs whitespace-pre-wrap text-ide-foreground">
          {quote}
        </pre>
      ) : null}
      {finding.suggested_fix ? (
        <p className="rounded-md border border-border bg-muted/40 p-2 text-xs break-words whitespace-pre-wrap">
          <span className="font-medium">Suggested fix:</span> {finding.suggested_fix}
        </p>
      ) : null}
      {finding.task_id ? (
        <p className="text-xs">
          <Link
            to={taskDetailUrl(projectId, finding.task_id)}
            className="text-accent hover:underline"
          >
            Open task <span className="font-mono break-all">{finding.task_key ?? "details"}</span>
          </Link>
        </p>
      ) : null}
    </li>
  );
}
