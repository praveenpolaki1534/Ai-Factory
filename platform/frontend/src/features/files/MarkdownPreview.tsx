import { CodeXml, Columns2, Eye, type LucideIcon } from "lucide-react";

import { Markdown } from "@/features/architecture/Markdown";
import { rawFileUrl } from "@/features/files/queries";
import { type MarkdownView } from "@/features/files/markdown-view";
import { cn } from "@/lib/utils";

const OPTIONS: { id: MarkdownView; label: string; icon: LucideIcon }[] = [
  { id: "preview", label: "Preview", icon: Eye },
  { id: "source", label: "Source", icon: CodeXml },
  { id: "split", label: "Split", icon: Columns2 },
];

/** Preview / Source / Split switch for the file header; Split only where there is room for it. */
export function MarkdownViewToggle({
  value,
  onChange,
  allowSplit,
}: {
  value: MarkdownView;
  onChange: (view: MarkdownView) => void;
  allowSplit: boolean;
}) {
  return (
    <div
      role="group"
      aria-label="Markdown view"
      className="inline-flex items-center rounded-md border border-ide-border p-0.5"
    >
      {OPTIONS.filter((o) => allowSplit || o.id !== "split").map(({ id, label, icon: Icon }) => {
        const selected = value === id;
        return (
          <button
            key={id}
            type="button"
            aria-pressed={selected}
            title={`${label} view`}
            onClick={() => {
              onChange(id);
            }}
            className={cn(
              "inline-flex h-6 items-center gap-1.5 rounded px-2 transition-colors max-sm:h-9 max-sm:px-3 pointer-coarse:h-9",
              selected
                ? "bg-ide-raised text-ide-foreground"
                : "text-ide-muted hover:text-ide-foreground",
            )}
          >
            <Icon aria-hidden="true" className="size-3.5" />
            <span className="sr-only sm:not-sr-only">{label}</span>
          </button>
        );
      })}
    </div>
  );
}

/**
 * A workspace Markdown file rendered as a document. Relative links open other workspace files;
 * images load only through the platform's own raw-file endpoint (never from other hosts).
 */
export function MarkdownPreview({
  projectId,
  gitRef,
  path,
  content,
  onOpenFile,
  className,
}: {
  projectId: string;
  gitRef: string;
  path: string;
  content: string;
  onOpenFile: (path: string) => void;
  className?: string;
}) {
  return (
    <div
      role="document"
      aria-label={`Preview of ${path}`}
      className={cn(
        "min-h-0 min-w-0 flex-1 overflow-y-auto bg-background text-foreground",
        className,
      )}
    >
      <div className="mx-auto w-full max-w-[68rem] px-4 py-6 sm:px-8 sm:py-10">
        {content.trim() === "" ? (
          <p className="text-sm text-muted-foreground">This file is empty.</p>
        ) : (
          <Markdown
            source={content}
            docPath={path}
            onOpenFile={onOpenFile}
            imageUrl={(image) => rawFileUrl(projectId, image, gitRef)}
            idPrefix="md-"
            toc
          />
        )}
      </div>
    </div>
  );
}
