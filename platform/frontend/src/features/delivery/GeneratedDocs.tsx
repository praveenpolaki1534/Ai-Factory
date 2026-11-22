import { useQueries } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";

import type { FileTree } from "@/api/contract";
import { ApiProblem } from "@/api/http";
import { projectPath, request } from "@/api/request";
import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton } from "@/components/status";
import { Markdown } from "@/features/architecture/Markdown";
import { markdownDocuments } from "@/features/delivery/documents";
import { FILE_OPS, rawFileUrl, useFileContent } from "@/features/files/queries";
import { canRequest, useServed } from "@/features/files/served";
import { cn } from "@/lib/utils";

const REF = "head";
/** Where the build writes documents: the project's docs, the factory's context, the release. */
const ROOTS = ["docs", ".ai-factory", "delivery"] as const;
const TREE_DEPTH = 5;

function isMissingFolder(error: unknown): boolean {
  return error instanceof ApiProblem && error.status === 404;
}

/**
 * The documents in the project's repository (`docs/`, `.ai-factory/`, `delivery/`), read-only,
 * from the same tree and content endpoints the Files page uses. Whatever Markdown is there is
 * listed; a folder the repository does not have is simply empty.
 */
export function GeneratedDocs({ projectId }: { projectId: string }) {
  const treeServed = useServed(FILE_OPS.tree);
  const contentServed = useServed(FILE_OPS.content);
  const navigate = useNavigate();
  const trees = useQueries({
    queries: ROOTS.map((root) => ({
      queryKey: ["project", projectId, "files", "tree", REF, root, "documents"] as const,
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        request<FileTree>("GET", projectPath(projectId, "/files"), {
          query: { ref: REF, path: root, depth: TREE_DEPTH },
          signal,
        }),
      enabled: canRequest(treeServed) && projectId !== "",
      staleTime: 30_000,
      retry: false,
    })),
  });
  const [picked, setPicked] = useState<string | null>(null);
  const documents = markdownDocuments(trees.map((t) => t.data));
  const selected = picked !== null && documents.includes(picked) ? picked : (documents[0] ?? null);
  const content = useFileContent(projectId, REF, selected, contentServed);

  const pending = trees.some((t) => t.isPending);
  const failed = trees.find((t) => t.isError && !isMissingFolder(t.error));
  const filesUrl = (path: string) =>
    `${projectUrl(projectId, "files")}?open=${encodeURIComponent(path)}`;

  return (
    <section
      aria-label="Documentation"
      className="space-y-3 rounded-xl border border-border bg-card p-5 text-sm"
    >
      <h2 className="text-base font-semibold">Documentation</h2>
      {treeServed === "missing" || contentServed === "missing" ? (
        <WaitingOnBackend
          compact
          operation={treeServed === "missing" ? FILE_OPS.tree : FILE_OPS.content}
          feature="The project's documents"
          phase="P3"
        />
      ) : pending ? (
        <Skeleton className="h-24" />
      ) : failed && documents.length === 0 ? (
        <ProblemAlert error={failed.error} onRetry={() => void failed.refetch()} />
      ) : documents.length === 0 ? (
        <p className="text-muted-foreground">
          The repository has no Markdown documents under docs/, .ai-factory/ or delivery/ yet.
        </p>
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-[minmax(0,14rem)_minmax(0,1fr)]">
          <ul
            aria-label="Documents"
            className="max-h-40 space-y-0.5 overflow-y-auto rounded-md border border-border p-1 md:max-h-[28rem]"
          >
            {documents.map((path) => (
              <li key={path}>
                <button
                  type="button"
                  aria-current={path === selected ? "true" : undefined}
                  title={path}
                  onClick={() => {
                    setPicked(path);
                  }}
                  className={cn(
                    "flex w-full min-w-0 items-center gap-1.5 rounded px-2 py-1.5 text-left hover:bg-muted/60",
                    path === selected && "bg-accent-soft/60 font-medium",
                  )}
                >
                  <FileText aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
                  <span className="truncate font-mono text-xs">{path}</span>
                </button>
              </li>
            ))}
          </ul>
          <div
            role="region"
            aria-label={selected ? `Document ${selected}` : "Document"}
            className="max-h-[28rem] min-w-0 overflow-y-auto rounded-md border border-border p-3"
          >
            {content.isPending ? (
              <Skeleton className="h-24" />
            ) : content.isError ? (
              <ProblemAlert error={content.error} onRetry={() => void content.refetch()} />
            ) : content.data.binary || content.data.content === null ? (
              <p className="text-muted-foreground">This file cannot be shown as text.</p>
            ) : content.data.content.trim() === "" ? (
              <p className="text-muted-foreground">This document is empty.</p>
            ) : (
              <>
                <Markdown
                  source={content.data.content}
                  docPath={selected ?? ""}
                  onOpenFile={(path) => {
                    // Another listed document opens here; any other file opens in Files.
                    if (documents.includes(path)) setPicked(path);
                    else void navigate(filesUrl(path));
                  }}
                  fileHref={filesUrl}
                  imageUrl={(path) => rawFileUrl(projectId, path, REF)}
                  idPrefix="doc-"
                />
                {content.data.truncated ? (
                  <p className="mt-2 text-xs text-muted-foreground">
                    The document is long; the rest is in the Files page.
                  </p>
                ) : null}
              </>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
