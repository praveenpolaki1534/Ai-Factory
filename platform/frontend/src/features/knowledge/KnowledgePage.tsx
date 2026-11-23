import { BookOpen, FileText, Loader2 } from "lucide-react";
import { useParams, useSearchParams } from "react-router";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton } from "@/components/status";
import { Card } from "@/components/ui/field";
import { Markdown } from "@/features/architecture/Markdown";
import {
  KNOWLEDGE_OP,
  type Knowledge,
  changesText,
  readSummary,
  useKnowledge,
  useKnowledgeDocument,
} from "@/features/knowledge/queries";
import { formatBytes } from "@/features/projects/queries";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const FIRST = "PROJECT_OVERVIEW.md";

/**
 * `/projects/:id/knowledge`: the application knowledge base (17 §4): what the platform knows
 * about the code of the current version, in nine documents every agent reads before it changes
 * anything. Built in the worker from the code itself; this page only shows it.
 */
export function KnowledgePage() {
  const { projectId = "" } = useParams();
  const { available, query } = useKnowledge(projectId);
  const data = query.data;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 py-6 md:px-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <header>
          <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
            <BookOpen aria-hidden="true" className="size-6 text-accent" /> Knowledge Base
          </h1>
          <p className="text-sm text-muted-foreground">
            What the platform knows about this application, read from its code: stack, business
            logic, architecture, components, design system, API, data and conventions. Every agent
            reads it before changing anything.
          </p>
        </header>

        {available === "missing" ? (
          <WaitingOnBackend
            operation={KNOWLEDGE_OP}
            feature="The application knowledge base"
            phase="E2"
          />
        ) : query.isPending ? (
          <div className="space-y-3">
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-64 w-full" />
          </div>
        ) : query.isError ? (
          <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
        ) : data?.status === "unavailable" ? (
          <EmptyState title="No code to read yet">
            {data.reason ??
              "Import the application's repository or ZIP, or build it, and its knowledge base follows."}
          </EmptyState>
        ) : data?.status === "failed" ? (
          <Card>
            <div role="alert" className="space-y-1 text-sm">
              <p className="font-medium text-destructive">
                The knowledge base of commit{" "}
                <code className="font-mono">{(data.commit_sha ?? "").slice(0, 7)}</code> could not
                be built.
              </p>
              {data.reason ? <p className="text-muted-foreground">{data.reason}</p> : null}
              <p className="text-muted-foreground">
                {data.retry_at
                  ? `Opening this page after ${formatDateTime(data.retry_at)} builds it again.`
                  : "Opening this page again later builds it again."}
              </p>
            </div>
          </Card>
        ) : data?.status === "pending" ? (
          <Card>
            <p className="flex items-center gap-2 text-sm" role="status" aria-live="polite">
              <Loader2 aria-hidden="true" className="size-4 animate-spin text-accent" />
              Reading the code of commit{" "}
              <code className="font-mono">{(data.commit_sha ?? "").slice(0, 7)}</code>: modules,
              components, design tokens, endpoints and data. This takes up to a minute.
            </p>
          </Card>
        ) : data ? (
          <Ready projectId={projectId} knowledge={data} />
        ) : null}
      </div>
    </div>
  );
}

function Ready({ projectId, knowledge }: { projectId: string; knowledge: Knowledge }) {
  const [params, setParams] = useSearchParams();
  const documents = knowledge.documents ?? [];
  const names = documents.map((d) => d.name);
  const wanted = params.get("doc");
  const selected =
    wanted && names.includes(wanted) ? wanted : names.includes(FIRST) ? FIRST : (names[0] ?? null);
  const document = useKnowledgeDocument(projectId, knowledge.commit_sha ?? null, selected);
  const summary = readSummary(knowledge.summary);
  const title = documents.find((d) => d.name === selected)?.title ?? selected ?? "";

  return (
    <>
      <section aria-label="What the application is made of" className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          {summary.kind ? (
            <span className="text-sm font-medium capitalize">{summary.kind}</span>
          ) : null}
          {[...summary.stack, ...summary.databases].map((item) => (
            <span
              key={item}
              className="rounded-full border border-border bg-muted/50 px-2.5 py-0.5 text-xs"
            >
              {item}
            </span>
          ))}
        </div>
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          {summary.counts.map(({ label, value }) => (
            <div key={label} className="rounded-lg border border-border bg-card px-3 py-2">
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="text-lg font-semibold tabular-nums">{value.toLocaleString()}</dd>
            </div>
          ))}
        </dl>
        <p className="text-xs text-muted-foreground">
          {summary.services.length > 0 ? `Services: ${summary.services.join(", ")}. ` : ""}
          {summary.detailedModel
            ? "Use cases, roles, policies and tables were read from the code."
            : "This stack's use cases and tables are not read in detail yet; routes, components and tokens are."}{" "}
          Built from commit{" "}
          <code className="font-mono">{(knowledge.commit_sha ?? "").slice(0, 7)}</code>
          {knowledge.version_no != null ? ` (version ${String(knowledge.version_no)})` : ""}
          {knowledge.generated_at ? ` on ${formatDateTime(knowledge.generated_at)}` : ""}; runs
          carry it in <code className="font-mono">.ai-factory/knowledge/</code>.
        </p>
        {summary.changes && summary.changesSince ? (
          <p className="text-sm">
            <span className="font-medium">Since commit </span>
            <code className="font-mono">{summary.changesSince.slice(0, 7)}</code>:{" "}
            {changesText(summary.changes)}. The project overview lists them.
          </p>
        ) : null}
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[15rem_minmax(0,1fr)]">
        <nav aria-label="Knowledge documents">
          <ul className="flex gap-1 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible lg:pb-0">
            {documents.map((doc) => {
              const active = doc.name === selected;
              return (
                <li key={doc.name} className="shrink-0">
                  <button
                    type="button"
                    aria-current={active ? "page" : undefined}
                    onClick={() => {
                      setParams(
                        (current) => {
                          const next = new URLSearchParams(current);
                          next.set("doc", doc.name);
                          return next;
                        },
                        { replace: true },
                      );
                    }}
                    className={cn(
                      "flex min-h-10 w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm whitespace-nowrap",
                      active
                        ? "bg-accent-soft font-medium text-accent"
                        : "text-muted-foreground hover:bg-muted hover:text-foreground",
                    )}
                  >
                    <FileText aria-hidden="true" className="size-4 shrink-0" />
                    <span className="flex-1">{doc.title}</span>
                    <span className="hidden text-xs tabular-nums lg:inline">
                      {formatBytes(doc.bytes)}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>
        <Card className="min-w-0">
          {document.isPending ? (
            <div className="space-y-3" aria-label={`Loading ${title}`}>
              <Skeleton className="h-8 w-1/2" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-5/6" />
            </div>
          ) : document.isError ? (
            <ProblemAlert error={document.error} onRetry={() => void document.refetch()} />
          ) : (
            <article aria-label={title}>
              <Markdown source={document.data} idPrefix="kb-" className="max-w-[80ch]" />
            </article>
          )}
        </Card>
      </div>
    </>
  );
}
