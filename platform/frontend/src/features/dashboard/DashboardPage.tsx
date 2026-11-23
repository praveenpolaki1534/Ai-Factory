/**
 * Overview (02 §8.1, FR-UI-01). Project counts come from the project list; spend and tokens from the
 * org usage ledger; runs, agents and quality rates from `GET /orgs/{org_id}/dashboard` when the API
 * serves it. Missing sources say so instead of showing placeholders (FR-UI-12).
 */
import { ArrowUpRight, Building2, ChartColumn, PackagePlus } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { BarList } from "@/components/charts/BarList";
import { StatTile } from "@/components/charts/StatTile";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { buttonVariants } from "@/components/ui/button-variants";
import type { OrgDashboard } from "@/api/contract";
import { lastDays, totalTokens, useOrgDashboard, useOrgUsage } from "@/features/analytics/queries";
import { roleInfo } from "@/features/execution/roles";
import { ApiStatusCard } from "@/features/health/ApiStatusCard";
import { projectStatusTone } from "@/features/projects/project-status";
import { isActive, type Project, useProjectSummary } from "@/features/projects/queries";
import { useSession } from "@/features/session/org-context";
import { canCreateProjects } from "@/features/session/queries";
import { formatCount, formatRelative, percent } from "@/lib/format";
import { formatUsd } from "@/lib/money";
import { LineTrack } from "@/features/workflow/LineTrack";

const WINDOW = lastDays(30);

export function DashboardPage() {
  const { org, me } = useSession();
  const orgId = org?.id ?? "";
  const summary = useProjectSummary(orgId);
  const dashboard = useOrgDashboard(orgId);
  const canCreate = org ? canCreateProjects(org.role) : false;

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-3xl font-semibold">Overview</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Welcome back, {me.user.display_name}.
            {org ? ` This is what ${org.name}'s factory is doing.` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link to="/analytics" className={buttonVariants({ variant: "outline" })}>
            <ChartColumn aria-hidden="true" className="size-4" /> Organization analytics
          </Link>
          {canCreate ? (
            <Link to="/projects/new" className={buttonVariants({ variant: "signal" })}>
              <PackagePlus aria-hidden="true" className="size-4" /> Build new application
            </Link>
          ) : null}
        </div>
      </header>

      <section
        aria-label="Factory at a glance"
        className="overflow-hidden rounded-2xl border border-border bg-card"
      >
        <div className="grid grid-cols-2 gap-x-6 gap-y-5 border-b border-border p-5 sm:grid-cols-4 md:px-6">
          <ProjectCounts summary={summary} />
          <RunCounts dashboard={dashboard} />
        </div>
        <OnTheLine summary={summary} canCreate={canCreate} />
      </section>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <SpendPanel orgId={orgId} />
        <div className="grid content-start gap-5">
          <QualityPanel dashboard={dashboard} />
          <RecentActivity dashboard={dashboard} />
        </div>
      </div>

      <ApiStatusCard />
    </div>
  );
}

type Summary = ReturnType<typeof useProjectSummary>;
type Dashboard = ReturnType<typeof useOrgDashboard>;

function ProjectCounts({ summary }: { summary: Summary }) {
  if (summary.isPending) {
    return (
      <>
        <Skeleton className="h-14" />
        <Skeleton className="h-14" />
        <Skeleton className="h-14" />
      </>
    );
  }
  if (summary.isError) {
    return (
      <div className="col-span-full">
        <ProblemAlert error={summary.error} onRetry={() => void summary.refetch()} />
      </div>
    );
  }
  const items = summary.data.items;
  const more = summary.data.next_cursor !== null;
  const count = (n: number) => `${String(n)}${more ? "+" : ""}`;
  return (
    <>
      <StatTile size="lg" label="Projects" value={count(items.length)} />
      <StatTile
        size="lg"
        label="Active"
        value={count(items.filter((p) => isActive(p.status)).length)}
      />
      <StatTile
        size="lg"
        label="Completed"
        value={count(items.filter((p) => p.status === "completed").length)}
      />
    </>
  );
}

function RunCounts({ dashboard }: { dashboard: Dashboard }) {
  if (dashboard.notServed) {
    return (
      <div className="col-span-2 flex items-center sm:col-span-3">
        <WaitingOnBackend
          compact
          operation="GET /api/v1/orgs/{org_id}/dashboard"
          feature="Running agents, failed tasks and the run success rate"
          phase="P4"
        />
      </div>
    );
  }
  if (dashboard.query.isPending) {
    return (
      <>
        <Skeleton className="h-14" />
        {/* Placeholders for the hidden Failed tasks and Run success rate tiles.
        <Skeleton className="h-14" />
        <Skeleton className="h-14" />
        */}
      </>
    );
  }
  if (dashboard.query.isError) {
    return (
      <div className="col-span-2 sm:col-span-3">
        <ProblemAlert
          error={dashboard.query.error}
          onRetry={() => void dashboard.query.refetch()}
        />
      </div>
    );
  }
  const d = dashboard.query.data;
  return (
    <>
      <StatTile size="lg" label="Running agents" value={d.agents.running.toLocaleString("en-US")} />
      {/* Hidden for now: Failed tasks and Run success rate.
      <StatTile
        size="lg"
        label="Failed tasks"
        value={d.executions.failed.toLocaleString("en-US")}
        detail={`Last ${d.executions.window}`}
      />
      <StatTile
        size="lg"
        label="Run success rate"
        value={percent(d.success_rate.value)}
        detail={d.success_rate.definition}
      />
      */}
    </>
  );
}

function SpendPanel({ orgId }: { orgId: string }) {
  const byRole = useOrgUsage(orgId, "agent_role", WINDOW);
  return (
    <Section
      title="AI spend, last 30 days"
      action={<SectionLink to="/analytics">Analytics</SectionLink>}
    >
      {byRole.available === "missing" ? (
        <WaitingOnBackend
          compact
          operation="GET /api/v1/orgs/{org_id}/usage"
          feature="AI spend and tokens"
          phase="P2"
        />
      ) : byRole.isPending ? (
        <Skeleton className="h-40" />
      ) : byRole.isError ? (
        <ProblemAlert error={byRole.error} onRetry={() => void byRole.refetch()} />
      ) : (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
            <StatTile label="Estimated cost" value={formatUsd(byRole.data.totals.cost_usd)} />
            <StatTile label="Total tokens" value={formatCount(totalTokens(byRole.data.totals))} />
            <StatTile
              label="Cached tokens"
              value={formatCount(byRole.data.totals.cache_read_input_tokens)}
              detail={`${percent(byRole.data.totals.cache_hit_ratio)} of input`}
            />
          </div>
          <div>
            <h3 className="mb-2 text-sm font-medium">Cost per agent</h3>
            <BarList
              label="Cost per agent, last 30 days"
              empty="No agent calls in the last 30 days."
              rows={byRole.data.groups.map((g, i) => {
                const info = g.key ? roleInfo(g.key) : null;
                return {
                  key: g.key ?? `none-${String(i)}`,
                  label: info ? info.name : "Platform utility calls",
                  detail: `${formatCount(totalTokens(g))} tokens`,
                  value: Number(g.cost_usd),
                  display: formatUsd(g.cost_usd),
                  ...(info ? { swatch: info.accent } : {}),
                };
              })}
              limit={6}
              formatOther={(v) => `$${v.toFixed(2)}`}
            />
          </div>
        </div>
      )}
    </Section>
  );
}

function rate(value: OrgDashboard["test_pass_rate"]): { value: string; detail: string | null } {
  // No finished gate or test run in the window: no rate, never a guess.
  if (value.value === null) return { value: "–", detail: `No data in the last ${value.window}` };
  return { value: percent(value.value), detail: value.definition };
}

function QualityPanel({ dashboard }: { dashboard: Dashboard }) {
  return (
    <Section title="Quality gates">
      {dashboard.notServed ? (
        <WaitingOnBackend
          compact
          operation="GET /api/v1/orgs/{org_id}/dashboard"
          feature="Build success and test pass rates"
          phase="P4"
        />
      ) : dashboard.query.isPending ? (
        <Skeleton className="h-20" />
      ) : dashboard.query.isError ? (
        <ProblemAlert
          error={dashboard.query.error}
          onRetry={() => void dashboard.query.refetch()}
        />
      ) : (
        (() => {
          const build = rate(dashboard.query.data.build_success_rate);
          const tests = rate(dashboard.query.data.test_pass_rate);
          return (
            <div className="grid grid-cols-2 gap-4">
              <StatTile label="Build success rate" value={build.value} detail={build.detail} />
              <StatTile label="Test pass rate" value={tests.value} detail={tests.detail} />
            </div>
          );
        })()
      )}
    </Section>
  );
}

/** Every recent project as a production line: where it is, and the way into its office. */
function OnTheLine({ summary, canCreate }: { summary: Summary; canCreate: boolean }) {
  return (
    <div className="p-5 md:px-6">
      <div className="mb-3 flex items-center justify-between gap-3">
        <h2 className="font-semibold">On the line</h2>
        <SectionLink to="/projects">All projects</SectionLink>
      </div>
      {summary.isPending ? (
        <Skeleton className="h-40" />
      ) : summary.isError ? null : summary.data.items.length === 0 ? (
        <EmptyState
          title="No projects yet"
          action={
            canCreate ? (
              <Link to="/projects/new" className={buttonVariants({ variant: "signal" })}>
                <PackagePlus aria-hidden="true" className="size-4" /> Build new application
              </Link>
            ) : null
          }
        >
          Describe what to build, upload your documents and start the factory.
        </EmptyState>
      ) : (
        <ul className="divide-y divide-border">
          {summary.data.items.slice(0, 6).map((p) => (
            <ProjectLine key={p.id} project={p} />
          ))}
        </ul>
      )}
    </div>
  );
}

function ProjectLine({ project }: { project: Project }) {
  const status = projectStatusTone(project.status);
  return (
    <li className="grid items-center gap-x-6 gap-y-2.5 py-3.5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)_auto]">
      <div className="min-w-0">
        <Link
          to={projectUrl(project.id)}
          className="block truncate font-medium hover:underline"
          title={project.name}
        >
          {project.name}
        </Link>
        <p className="truncate text-xs text-muted-foreground">
          <span className="capitalize">{project.mode}</span> project, active{" "}
          {formatRelative(project.last_activity_at)}
        </p>
      </div>
      <LineTrack status={project.status} showLabels />
      <div className="flex items-center justify-between gap-3 lg:justify-end">
        <StatusBadge tone={status.tone} label={status.label} />
        <Link
          to={projectUrl(project.id, "office")}
          className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-sm text-accent hover:bg-accent-soft max-sm:py-2"
          aria-label={`Open the Virtual Office of ${project.name}`}
        >
          <Building2 aria-hidden="true" className="size-4" /> Office
        </Link>
      </div>
    </li>
  );
}

function RecentActivity({ dashboard }: { dashboard: Dashboard }) {
  return (
    <Section title="Recent activity">
      {dashboard.notServed ? (
        <WaitingOnBackend
          compact
          operation="GET /api/v1/orgs/{org_id}/dashboard"
          feature="Activity across projects"
          phase="P4"
        />
      ) : dashboard.query.isPending ? (
        <Skeleton className="h-32" />
      ) : dashboard.query.isError ? null : dashboard.query.data.recent_activity.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No runs yet. Activity from every project you can see shows up here.
        </p>
      ) : (
        <ol className="space-y-3">
          {dashboard.query.data.recent_activity.slice(0, 8).map((a) => (
            <li key={a.id} className="text-sm">
              <p>
                <Link
                  to={projectUrl(a.project.id, "office")}
                  className="font-medium hover:underline"
                >
                  {a.project.name}
                </Link>{" "}
                {a.summary}
              </p>
              <p className="text-xs text-muted-foreground">{formatRelative(a.created_at)}</p>
            </li>
          ))}
        </ol>
      )}
    </Section>
  );
}

function Section({
  title,
  action,
  children,
}: {
  title: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      aria-label={title}
      className="min-w-0 space-y-4 rounded-2xl border border-border bg-card p-5"
    >
      <div className="flex items-center justify-between gap-3">
        <h2 className="font-semibold">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function SectionLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link to={to} className="inline-flex items-center gap-0.5 text-sm text-accent hover:underline">
      {children}
      <ArrowUpRight aria-hidden="true" className="size-3.5" />
    </Link>
  );
}
