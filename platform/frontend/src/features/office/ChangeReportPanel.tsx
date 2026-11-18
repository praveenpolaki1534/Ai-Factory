import { Download, FileText, Loader2 } from "lucide-react";
import { useState } from "react";

import { ProblemAlert, Skeleton } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Markdown } from "@/features/architecture/Markdown";
import { summaryOf, useChangeReport } from "@/features/office/change-report";

interface Props {
  projectId: string;
  runId: string;
  runNo: number;
}

/** What a finished modernize or feature run changed (15 §20): the files with their tasks, the
 * gates before and after, the test comparison and the known issues. */
export function ChangeReportPanel({ projectId, runId, runNo }: Props) {
  const [open, setOpen] = useState(false);
  const report = useChangeReport(projectId, runId, open);
  if (!report.served) return null;
  const item = report.item.data;
  const markdown = report.markdown.data;
  if (!item) {
    // The worker writes it seconds after the run ends.
    return item === null && report.item.isFetching ? (
      <p className="flex items-center gap-2 border-t border-border pt-3 text-muted-foreground">
        <Loader2 aria-hidden="true" className="size-4 animate-spin" />
        Writing the change report…
      </p>
    ) : null;
  }
  const summary = summaryOf(item);
  const download = () => {
    if (!markdown) return;
    const url = URL.createObjectURL(new Blob([markdown], { type: "text/markdown;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `change-report-run-${String(runNo)}.md`;
    link.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div aria-label="Change report" role="region" className="space-y-2 border-t border-border pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-medium">Change report</p>
          <p className="text-xs text-muted-foreground">
            {summary.filesChanged} file{summary.filesChanged === 1 ? "" : "s"} changed, +
            {summary.linesAdded} -{summary.linesRemoved} lines: what changed, the checks before and
            after, and what is still open.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            variant="outline"
            aria-expanded={open}
            onClick={() => {
              setOpen((value) => !value);
            }}
          >
            <FileText aria-hidden="true" className="size-4" />
            {open ? "Hide report" : "Show report"}
          </Button>
          {markdown ? (
            <Button size="sm" variant="outline" onClick={download}>
              <Download aria-hidden="true" className="size-4" />
              Download Markdown
            </Button>
          ) : null}
        </div>
      </div>
      {!open ? null : report.markdown.isError ? (
        <ProblemAlert error={report.markdown.error} />
      ) : markdown ? (
        <div className="max-h-[32rem] overflow-y-auto rounded-md border border-border p-4">
          <Markdown source={markdown} />
        </div>
      ) : (
        <Skeleton className="h-40" />
      )}
    </div>
  );
}
