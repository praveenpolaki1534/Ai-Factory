import { ArrowLeft, Download, FileText, RefreshCw, ShieldAlert, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { ApiProblem } from "@/api/http";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { buttonVariants } from "@/components/ui/button-variants";
import { Card, Field, Textarea } from "@/components/ui/field";
import { Tabs } from "@/components/ui/tabs";
import { projectUrl } from "@/app/shell/current-project";
import {
  type Chunk,
  type DocumentDetail,
  documentDownloadUrl,
  findingsOf,
  useChunks,
  useDocument,
  useReleaseChunk,
  useReprocess,
} from "@/features/documents/queries";
import {
  canReprocess,
  documentTone,
  formatBytes,
  type ScanSummary,
  scanSummary,
  useProject,
} from "@/features/projects/queries";
import { formatCount, formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

type Filter = "all" | "quarantined";

const VERDICT: Record<Chunk["scan_verdict"], { tone: Tone; label: string }> = {
  clean: { tone: "ok", label: "Clean" },
  warning: { tone: "warn", label: "Warning" },
  critical: { tone: "fail", label: "Critical" },
};

/**
 * `/projects/:projectId/documents/:documentId`: what the factory extracted from a document and
 * what the prompt-injection scan found (09 SC-38). Critical chunks are quarantined: agents never
 * see them until a maintainer releases them with a reason.
 */
export function DocumentPage() {
  const { projectId = "", documentId = "" } = useParams();
  const project = useProject(projectId);
  const doc = useDocument(projectId, documentId);
  const role = project.data?.my_role;
  const canWrite = role === "maintainer" || role === "editor";

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-4 md:p-6">
      <div className="mx-auto max-w-5xl space-y-6">
        <Link
          to={projectUrl(projectId)}
          className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft aria-hidden="true" className="size-4" /> Project overview
        </Link>
        {doc.isPending ? (
          <Skeleton className="h-48" />
        ) : doc.isError ? (
          doc.error instanceof ApiProblem && doc.error.status === 404 ? (
            <EmptyState title="Document not found">
              It may have been deleted. Documents that were replaced keep their own page.
            </EmptyState>
          ) : (
            <ProblemAlert error={doc.error} onRetry={() => void doc.refetch()} />
          )
        ) : (
          <>
            <Header projectId={projectId} doc={doc.data} canWrite={canWrite} />
            <ScanCard scan={scanSummary(doc.data.injection_scan)} />
            <Chunks
              projectId={projectId}
              documentId={documentId}
              canRelease={role === "maintainer"}
              ingested={doc.data.status === "ingested"}
            />
          </>
        )}
      </div>
    </div>
  );
}

function Header({
  projectId,
  doc,
  canWrite,
}: {
  projectId: string;
  doc: DocumentDetail;
  canWrite: boolean;
}) {
  const tone = documentTone(doc.status, doc.metadata);
  const reprocess = useReprocess(projectId);
  const error = doc.error;
  const errorText =
    error && typeof error.detail === "string"
      ? error.detail
      : error && typeof error.code === "string"
        ? error.code.replaceAll("_", " ")
        : null;
  return (
    <header className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
            <FileText aria-hidden="true" className="size-6 shrink-0 text-muted-foreground" />
            <span className="truncate">{doc.filename}</span>
          </h1>
          <StatusBadge tone={tone.tone} label={tone.label} />
        </div>
        <div className="flex flex-wrap gap-2">
          <a
            href={documentDownloadUrl(projectId, doc.id)}
            className={buttonVariants({ size: "sm", variant: "outline" })}
          >
            <Download aria-hidden="true" className="size-4" /> Download
          </a>
          {canWrite && reprocess.available !== "missing" ? (
            <Button
              size="sm"
              variant="outline"
              disabled={!canReprocess(doc.status) || reprocess.mutation.isPending}
              title={
                canReprocess(doc.status) ? undefined : "Wait for the current ingestion to finish"
              }
              onClick={() => {
                reprocess.mutation.mutate(doc.id, {
                  onSuccess: () => {
                    toast.ok(
                      "Ingestion queued",
                      "Chunks are rebuilt. Releases stay for text that did not change.",
                    );
                  },
                  onError: (e) => {
                    toast.error("Could not reprocess the document", e);
                  },
                });
              }}
            >
              <RefreshCw aria-hidden="true" className="size-4" /> Reprocess
            </Button>
          ) : null}
        </div>
      </div>
      {doc.status === "failed" && errorText ? (
        <p
          role="alert"
          className="rounded-md border border-destructive/40 p-3 text-sm text-destructive"
        >
          Ingestion failed: {errorText}.
        </p>
      ) : null}
      <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
        <Fact label="Kind" value={doc.doc_kind.replaceAll("_", " ")} />
        <Fact label="Size" value={formatBytes(doc.size_bytes)} />
        <Fact label="Pages" value={doc.page_count === null ? "–" : String(doc.page_count)} />
        <Fact
          label="Tokens"
          value={doc.token_count === null ? "–" : formatCount(doc.token_count)}
        />
        <Fact label="Language" value={doc.language ?? "–"} />
        <Fact label="Uploaded by" value={doc.uploaded_by?.display_name ?? "–"} />
        <Fact label="Uploaded" value={formatDateTime(doc.created_at)} />
        <Fact label="Ingested" value={doc.ingested_at ? formatDateTime(doc.ingested_at) : "–"} />
      </dl>
    </header>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-medium">{value}</dd>
    </div>
  );
}

function ScanCard({ scan }: { scan: ScanSummary | null }) {
  if (!scan) {
    return (
      <Card className="text-sm text-muted-foreground">
        The injection scan runs when the document is ingested.
      </Card>
    );
  }
  const flagged = scan.verdict !== "clean";
  return (
    <Card
      aria-label="Injection scan"
      className={cn(
        "flex gap-3 text-sm",
        scan.verdict === "critical" && "border-destructive/50",
        scan.verdict === "warning" && "border-warning-fill/60",
      )}
    >
      {flagged ? (
        <ShieldAlert aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-warning" />
      ) : (
        <ShieldCheck aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-success" />
      )}
      <div className="space-y-1">
        <p className="font-medium">
          {scan.verdict === "critical"
            ? `Injection scan: ${String(scan.criticalChunks)} critical ${scan.criticalChunks === 1 ? "chunk" : "chunks"}`
            : scan.verdict === "warning"
              ? `Injection scan: ${String(scan.warningChunks)} ${scan.warningChunks === 1 ? "chunk" : "chunks"} with warnings`
              : "Injection scan: clean"}
        </p>
        <p className="text-muted-foreground">
          {scan.verdict === "critical"
            ? "Critical chunks are quarantined: agents never see them until a maintainer releases them. "
            : scan.verdict === "warning"
              ? "Agents see these chunks with the suspicious text marked as untrusted. "
              : ""}
          {scan.redactions > 0
            ? `${String(scan.redactions)} ${scan.redactions === 1 ? "secret was" : "secrets were"} redacted before storage. `
            : ""}
          {scan.scannedAt ? `Scanned ${formatDateTime(scan.scannedAt)}.` : ""}
        </p>
      </div>
    </Card>
  );
}

function Chunks({
  projectId,
  documentId,
  canRelease,
  ingested,
}: {
  projectId: string;
  documentId: string;
  canRelease: boolean;
  ingested: boolean;
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const chunks = useChunks(projectId, documentId, filter === "quarantined");
  const items = chunks.query.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <section aria-labelledby="chunks-title" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="chunks-title" className="text-lg font-semibold">
          Extracted text
        </h2>
        <Tabs
          label="Which chunks"
          items={[
            { id: "all", label: "All chunks" },
            { id: "quarantined", label: "Quarantined" },
          ]}
          value={filter}
          onChange={setFilter}
        />
      </div>
      {chunks.available === "missing" ? (
        <WaitingOnBackend
          compact
          operation="GET /api/v1/projects/{project_id}/documents/{document_id}/chunks"
          feature="Document chunks"
          phase="P4"
        />
      ) : chunks.query.isPending ? (
        <Skeleton className="h-40" />
      ) : chunks.query.isError ? (
        <ProblemAlert error={chunks.query.error} onRetry={() => void chunks.query.refetch()} />
      ) : items.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {filter === "quarantined"
            ? "Nothing is quarantined. Agents see every chunk of this document."
            : ingested
              ? "This document produced no text."
              : "Chunks appear once the document is ingested."}
        </p>
      ) : (
        <ol className="space-y-3">
          {items.map((chunk) => (
            <ChunkCard
              key={chunk.id}
              chunk={chunk}
              projectId={projectId}
              documentId={documentId}
              canRelease={canRelease}
            />
          ))}
        </ol>
      )}
      {chunks.query.hasNextPage ? (
        <Button
          variant="outline"
          size="sm"
          disabled={chunks.query.isFetchingNextPage}
          onClick={() => void chunks.query.fetchNextPage()}
        >
          {chunks.query.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      ) : null}
    </section>
  );
}

function pages(chunk: Chunk): string | null {
  if (chunk.page_from === null) return null;
  return chunk.page_to !== null && chunk.page_to !== chunk.page_from
    ? `Pages ${String(chunk.page_from)}–${String(chunk.page_to)}`
    : `Page ${String(chunk.page_from)}`;
}

function ChunkCard({
  chunk,
  projectId,
  documentId,
  canRelease,
}: {
  chunk: Chunk;
  projectId: string;
  documentId: string;
  canRelease: boolean;
}) {
  const verdict = VERDICT[chunk.scan_verdict];
  const findings = findingsOf(chunk);
  const where = [chunk.heading_path.join(" › "), pages(chunk)].filter(Boolean).join(" · ");
  return (
    <li
      aria-label={`Chunk ${String(chunk.ordinal)}`}
      className={cn(
        "space-y-3 rounded-lg border bg-card p-4 text-sm",
        chunk.quarantined ? "border-destructive/50" : "border-border",
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs text-muted-foreground">#{chunk.ordinal}</span>
        <span className="min-w-0 flex-1 truncate font-medium">{where || chunk.kind}</span>
        <span className="text-xs text-muted-foreground">
          {formatCount(chunk.content_tokens)} tokens
        </span>
        <StatusBadge tone={verdict.tone} label={verdict.label} />
        {chunk.quarantined ? (
          <StatusBadge tone="fail" label="Quarantined" />
        ) : chunk.released_at ? (
          <StatusBadge tone="warn" label="Released" />
        ) : null}
      </div>
      {findings.length > 0 ? (
        <ul className="space-y-1.5" aria-label="Findings">
          {findings.map((f, i) => (
            <li
              key={`${f.description}:${String(i)}`}
              className="flex flex-wrap items-baseline gap-2"
            >
              <span
                className={cn(
                  "rounded px-1.5 py-0.5 text-xs font-medium uppercase",
                  f.severity === "critical"
                    ? "bg-destructive/10 text-destructive"
                    : "bg-warning-fill/15 text-warning",
                )}
              >
                {f.severity}
              </span>
              <span>{f.description}</span>
              {f.line !== null ? (
                <span className="text-xs text-muted-foreground">line {f.line}</span>
              ) : null}
              {f.match ? (
                <code className="max-w-full truncate rounded bg-muted px-1.5 py-0.5 font-mono text-xs">
                  {f.match}
                </code>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {chunk.released_at ? (
        <p className="text-muted-foreground">
          Released to agents {formatDateTime(chunk.released_at)}
          {chunk.release_note ? `: “${chunk.release_note}”` : "."}
        </p>
      ) : null}
      {chunk.redactions_count > 0 ? (
        <p className="text-xs text-muted-foreground">
          {chunk.redactions_count} {chunk.redactions_count === 1 ? "secret" : "secrets"} redacted
        </p>
      ) : null}
      <details className="group">
        <summary className="cursor-pointer text-accent select-none">
          <span className="group-open:hidden">Show the text</span>
          <span className="hidden group-open:inline">Hide the text</span>
        </summary>
        {/* Plain text only: document content is untrusted and never rendered as markup. */}
        <pre className="mt-2 max-h-96 overflow-auto rounded-md bg-muted p-3 font-mono text-xs whitespace-pre-wrap">
          {chunk.content}
        </pre>
      </details>
      {chunk.quarantined && canRelease ? (
        <ReleaseForm chunk={chunk} projectId={projectId} documentId={documentId} />
      ) : null}
    </li>
  );
}

function ReleaseForm({
  chunk,
  projectId,
  documentId,
}: {
  chunk: Chunk;
  projectId: string;
  documentId: string;
}) {
  const release = useReleaseChunk(projectId, documentId);
  const [note, setNote] = useState("");
  const tooShort = note.trim().length < 3;
  const fields =
    release.mutation.error instanceof ApiProblem ? release.mutation.error.fieldErrors() : {};
  if (release.available === "missing") return null;
  return (
    <form
      className="space-y-2 rounded-md border border-border p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (tooShort) return;
        release.mutation.mutate(
          { chunkId: chunk.id, note: note.trim() },
          {
            onSuccess: () => {
              toast.ok("Chunk released", "Agents can read it from the next model call.");
            },
            onError: (e) => {
              toast.error("Could not release the chunk", e);
            },
          },
        );
      }}
    >
      <Field
        label="Why is this text safe for agents?"
        error={fields.note}
        hint="Recorded in the audit log with your name. The chunk stays marked critical."
      >
        {(props) => (
          <Textarea
            {...props}
            className="min-h-16"
            maxLength={1000}
            value={note}
            onChange={(e) => {
              setNote(e.target.value);
            }}
          />
        )}
      </Field>
      <Button
        type="submit"
        size="sm"
        variant="outline"
        disabled={tooShort || release.mutation.isPending}
      >
        Release to agents
      </Button>
    </form>
  );
}
