/** The analysis reports of an imported application (15 §15, P5 slice 13): features, API,
 * database, dependencies, architecture, security, technical debt and code quality, computed
 * from the source without a model. Each report is fetched when it is opened; what a report could
 * not check is said, with the reason. */
import { useState } from "react";

import { EmptyState, ProblemAlert, Skeleton } from "@/components/status";
import { Card } from "@/components/ui/field";
import {
  ANALYSIS_REPORTS,
  type AnalysisReport,
  type AnalysisReportType,
  useAnalysisReport,
} from "@/features/analysis/queries";
import { cn } from "@/lib/utils";

const MAX_ROWS = 50;
const MAX_COLUMNS = 6;
const HIDDEN = new Set(["report_type", "summary", "not_checked"]);
const SEVERITY: Record<string, string> = {
  high: "bg-destructive/15 text-destructive",
  medium: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  low: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
  info: "bg-muted text-muted-foreground",
};

function humanize(key: string): string {
  const words = key.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** A value as one line of text: lists joined, objects as "key: value". */
function text(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) {
    return value.length === 0 ? "—" : value.map((v) => text(v)).join(", ");
  }
  if (typeof value === "object") {
    return Object.entries(value as Record<string, unknown>)
      .map(([k, v]) => `${k}: ${text(v)}`)
      .join(" · ");
  }
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "string" || typeof value === "number") return String(value);
  return "—";
}

function Summary({ summary }: { summary: Record<string, unknown> }) {
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-3">
      {Object.entries(summary).map(([key, value]) => (
        <div key={key} className="min-w-0">
          <dt className="text-xs text-muted-foreground">{humanize(key)}</dt>
          <dd className="truncate font-medium" title={text(value)}>
            {text(value)}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Severity({ value }: { value: string }) {
  return (
    <span
      className={cn(
        "rounded-full px-2 py-0.5 text-xs font-medium",
        SEVERITY[value] ?? SEVERITY.info,
      )}
    >
      {value}
    </span>
  );
}

function Rows({ name, rows }: { name: string; rows: Record<string, unknown>[] }) {
  const columns = [...new Set(rows.slice(0, 20).flatMap((row) => Object.keys(row)))].slice(
    0,
    MAX_COLUMNS,
  );
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">{humanize(name)}</caption>
        <thead className="text-xs text-muted-foreground">
          <tr>
            {columns.map((column) => (
              <th key={column} scope="col" className="px-2 py-1 font-medium">
                {humanize(column)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.slice(0, MAX_ROWS).map((row, index) => (
            <tr key={index} className="border-t border-border align-top">
              {columns.map((column) => (
                <td key={column} className="max-w-xs px-2 py-1 break-words">
                  {column === "severity" && typeof row[column] === "string" ? (
                    <Severity value={row[column]} />
                  ) : (
                    text(row[column])
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > MAX_ROWS ? (
        <p className="mt-1 text-xs text-muted-foreground">
          and {rows.length - MAX_ROWS} more in the report
        </p>
      ) : null}
    </div>
  );
}

function Section({ name, value }: { name: string; value: unknown }) {
  let body;
  if (Array.isArray(value)) {
    if (value.every((v) => typeof v === "object" && v !== null && !Array.isArray(v))) {
      body = <Rows name={name} rows={value as Record<string, unknown>[]} />;
    } else {
      body = (
        <ul className="list-inside list-disc text-sm">
          {value.slice(0, MAX_ROWS).map((item, index) => (
            <li key={index}>{text(item)}</li>
          ))}
        </ul>
      );
    }
  } else {
    body = <p className="text-sm">{text(value)}</p>;
  }
  return (
    <section className="space-y-2">
      <h4 className="text-sm font-semibold">{humanize(name)}</h4>
      {body}
    </section>
  );
}

function ReportView({
  projectId,
  artifactId,
  label,
}: {
  projectId: string;
  artifactId: string;
  label: string;
}) {
  const query = useAnalysisReport(projectId, artifactId);
  if (query.isError) return <ProblemAlert error={query.error} />;
  if (!query.data) return <Skeleton className="h-40" />;
  const report: AnalysisReport = query.data;
  const sections = Object.entries(report).filter(
    ([key, value]) =>
      !HIDDEN.has(key) &&
      value !== null &&
      value !== undefined &&
      !(Array.isArray(value) && value.length === 0),
  );
  return (
    <Card className="space-y-5">
      <h3 className="font-semibold">{label}</h3>
      <Summary summary={report.summary} />
      {sections.map(([key, value]) => (
        <Section key={key} name={key} value={value} />
      ))}
      {report.not_checked.length > 0 ? (
        <section className="space-y-1 rounded-md bg-muted/60 p-3 text-sm">
          <h4 className="font-semibold">Not checked</h4>
          <ul className="space-y-1">
            {report.not_checked.map((item) => (
              <li key={item.what}>
                <span className="font-medium">{item.what}</span>
                <span className="text-muted-foreground"> — {item.why}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </Card>
  );
}

export function AnalysisReports({
  projectId,
  ids,
}: {
  projectId: string;
  ids: Partial<Record<AnalysisReportType, string>>;
}) {
  const available = ANALYSIS_REPORTS.filter((r) => ids[r.type] !== undefined);
  const [selected, setSelected] = useState<AnalysisReportType | undefined>(available[0]?.type);
  const current = available.find((r) => r.type === selected) ?? available[0];
  if (current === undefined) {
    return (
      <EmptyState title="No reports for this analysis">
        Analyses made before the reports existed have none; analyse the source again to get them.
      </EmptyState>
    );
  }
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[12rem_minmax(0,1fr)]">
      <nav aria-label="Analysis reports">
        <ul className="flex flex-wrap gap-2 lg:flex-col">
          {available.map((r) => (
            <li key={r.type}>
              <button
                type="button"
                aria-pressed={r.type === current.type}
                onClick={() => {
                  setSelected(r.type);
                }}
                className={cn(
                  "w-full rounded-md border border-border px-3 py-1.5 text-left text-sm",
                  r.type === current.type
                    ? "border-primary bg-primary/10 font-medium"
                    : "hover:bg-muted",
                )}
              >
                {r.label}
              </button>
            </li>
          ))}
        </ul>
      </nav>
      <ReportView
        key={current.type}
        projectId={projectId}
        artifactId={ids[current.type] ?? ""}
        label={current.label}
      />
    </div>
  );
}
