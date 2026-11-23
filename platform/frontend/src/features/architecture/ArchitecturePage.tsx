import { ListChecks, Network } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { ApiProblem } from "@/api/http";
import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Card } from "@/components/ui/field";
import { Markdown, Outline } from "@/features/architecture/Markdown";
import {
  ARCH_OPS,
  type ArchitectureVersion,
  useArchitecture,
  useArchitectureVersions,
  useModules,
} from "@/features/architecture/queries";
import { humanize, roleInfo } from "@/features/execution/roles";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

function docTone(status: string): { tone: Tone; label: string } {
  switch (status) {
    case "approved":
      return { tone: "ok", label: "Approved" };
    case "draft":
      return { tone: "warn", label: "Draft" };
    case "superseded":
      return { tone: "idle", label: "Superseded" };
    case "rejected":
      return { tone: "fail", label: "Rejected" };
    default:
      return { tone: "idle", label: humanize(status) };
  }
}

/** The architect's spec, its versions and the module map (13 §2.14, 04 architect role). */
export function ArchitecturePage() {
  const { projectId = "" } = useParams();
  const current = useArchitecture(projectId);
  const versions = useArchitectureVersions(projectId);
  // Older versions come as summaries; only the current version carries the full document.
  const [viewing, setViewing] = useState<ArchitectureVersion | null>(null);

  const doc = viewing ?? current.query.data ?? null;
  const markdown = viewing ? null : (current.query.data?.markdown ?? null);
  const architect = roleInfo("architect");

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 py-6 md:px-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
              <Network aria-hidden="true" className="size-6 text-accent" /> Architecture
            </h1>
            <p className="text-sm text-muted-foreground">
              Written by the {architect.name} during planning: modules, API contracts and decisions.
            </p>
          </div>
          <Link
            to={projectUrl(projectId, "tasks")}
            className="inline-flex items-center gap-2 rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted"
          >
            <ListChecks aria-hidden="true" className="size-4" /> Task graph
          </Link>
        </header>

        {current.served === "missing" ? (
          <WaitingOnBackend
            operation={ARCH_OPS.current}
            feature="The architecture document"
            phase="P3–P4"
          />
        ) : (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_16rem]">
            <Card className="min-w-0">
              {current.query.isPending ? (
                <div className="space-y-3">
                  <Skeleton className="h-8 w-1/2" />
                  <Skeleton className="h-4 w-full" />
                  <Skeleton className="h-4 w-5/6" />
                  <Skeleton className="h-4 w-2/3" />
                </div>
              ) : current.query.isError && !viewing ? (
                current.query.error instanceof ApiProblem && current.query.error.status === 404 ? (
                  <EmptyState title="No architecture yet">
                    The {architect.name} writes it after the requirements are analyzed. Start the
                    factory to begin planning.
                  </EmptyState>
                ) : (
                  <ProblemAlert
                    error={current.query.error}
                    onRetry={() => void current.query.refetch()}
                  />
                )
              ) : doc ? (
                <article
                  aria-label={`Architecture version ${String(doc.version)}`}
                  className="space-y-4"
                >
                  <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
                    <StatusBadge {...docTone(doc.status)} />
                    <span>Version {doc.version}</span>
                    <span>{formatDateTime(doc.created_at)}</span>
                    {viewing ? (
                      <button
                        type="button"
                        className="ml-auto text-accent hover:underline"
                        onClick={() => {
                          setViewing(null);
                        }}
                      >
                        Back to the current version
                      </button>
                    ) : null}
                  </div>
                  {doc.summary ? <p className="max-w-[75ch] text-base">{doc.summary}</p> : null}
                  {markdown ? (
                    <Markdown source={markdown} className="max-w-[75ch]" />
                  ) : viewing ? (
                    <p className="text-sm text-muted-foreground">
                      The full document is kept for the current version; earlier versions keep their
                      summary.
                    </p>
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      This version has no document text.
                    </p>
                  )}
                </article>
              ) : null}
            </Card>

            <aside className="space-y-6 lg:sticky lg:top-0 lg:self-start">
              {markdown ? (
                <section aria-labelledby="outline-title" className="space-y-2">
                  <h2 id="outline-title" className="text-sm font-medium">
                    On this page
                  </h2>
                  <Outline source={markdown} />
                </section>
              ) : null}
              <section aria-labelledby="history-title" className="space-y-2">
                <h2 id="history-title" className="text-sm font-medium">
                  Versions
                </h2>
                {versions.served === "missing" ? (
                  <WaitingOnBackend
                    compact
                    operation={ARCH_OPS.versions}
                    feature="Architecture history"
                    phase="P4"
                  />
                ) : versions.query.isPending ? (
                  <Skeleton className="h-16" />
                ) : versions.query.isError ? (
                  <ProblemAlert
                    error={versions.query.error}
                    onRetry={() => void versions.query.refetch()}
                  />
                ) : versions.query.data.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No versions yet.</p>
                ) : (
                  <ul className="space-y-1 text-sm">
                    {versions.query.data.map((v) => {
                      const selected = doc?.id === v.id;
                      return (
                        <li key={v.id}>
                          <button
                            type="button"
                            title={`Show version ${String(v.version)}`}
                            aria-current={selected ? "true" : undefined}
                            onClick={() => {
                              setViewing(v.id === current.query.data?.id ? null : v);
                            }}
                            className={cn(
                              "flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left hover:bg-muted disabled:cursor-default disabled:hover:bg-transparent",
                              selected && "bg-accent-soft",
                            )}
                          >
                            <span>
                              Version {v.version}
                              <span className="block text-xs text-muted-foreground">
                                {formatDateTime(v.created_at)}
                              </span>
                            </span>
                            <StatusBadge {...docTone(v.status)} />
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </section>
            </aside>
          </div>
        )}

        <ModulesSection projectId={projectId} />
      </div>
    </div>
  );
}

function ModulesSection({ projectId }: { projectId: string }) {
  const modules = useModules(projectId);
  return (
    <Card className="space-y-3" aria-labelledby="modules-title">
      <h2 id="modules-title" className="text-lg font-semibold">
        Modules
      </h2>
      {modules.served === "missing" ? (
        <WaitingOnBackend
          compact
          operation={ARCH_OPS.modules}
          feature="The module map"
          phase="P3–P4"
        />
      ) : modules.query.isPending ? (
        <Skeleton className="h-20" />
      ) : modules.query.isError ? (
        <ProblemAlert error={modules.query.error} onRetry={() => void modules.query.refetch()} />
      ) : modules.query.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          The module map appears once the architecture is designed.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-muted-foreground">
              <tr className="border-b border-border">
                <th scope="col" className="py-2 pr-4 font-medium">
                  Module
                </th>
                <th scope="col" className="py-2 pr-4 font-medium">
                  Owner
                </th>
                <th scope="col" className="py-2 pr-4 font-medium">
                  Paths
                </th>
                <th scope="col" className="py-2 font-medium">
                  Status
                </th>
              </tr>
            </thead>
            <tbody>
              {modules.query.data.map((m) => {
                const owner = m.owner_role ? roleInfo(m.owner_role) : null;
                return (
                  <tr key={m.id} className="border-b border-border last:border-0">
                    <td className="py-2 pr-4 align-top">
                      <span className="font-medium">{m.name}</span>
                      <span className="block font-mono text-xs text-muted-foreground">
                        {m.module_key}
                      </span>
                    </td>
                    <td className="py-2 pr-4 align-top">
                      {owner ? (
                        <span className="inline-flex items-center gap-2">
                          <span
                            aria-hidden="true"
                            className="size-2.5 rounded-full"
                            style={{ backgroundColor: owner.accent }}
                          />
                          {owner.name}
                        </span>
                      ) : (
                        <span className="text-muted-foreground">Unassigned</span>
                      )}
                    </td>
                    <td className="py-2 pr-4 align-top font-mono text-xs">
                      {m.paths.slice(0, 4).join(", ")}
                      {m.paths.length > 4 ? ` and ${String(m.paths.length - 4)} more` : ""}
                    </td>
                    <td className="py-2 align-top">{humanize(m.status)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
