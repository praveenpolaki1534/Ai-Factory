import type { DiffFile, DiffHunk } from "@/api/contract";
import { cn } from "@/lib/utils";

interface Row {
  key: string;
  op: "+" | "-" | " " | "@";
  oldNo: number | null;
  newNo: number | null;
  text: string;
}

function rowsFor(hunks: DiffHunk[]): Row[] {
  const rows: Row[] = [];
  hunks.forEach((hunk, h) => {
    rows.push({
      key: `h${String(h)}`,
      op: "@",
      oldNo: null,
      newNo: null,
      text: `@@ -${String(hunk.old_start)},${String(hunk.old_lines)} +${String(hunk.new_start)},${String(hunk.new_lines)} @@`,
    });
    let oldNo = hunk.old_start;
    let newNo = hunk.new_start;
    hunk.lines.forEach((line, i) => {
      const key = `h${String(h)}l${String(i)}`;
      if (line.op === "+") {
        rows.push({ key, op: "+", oldNo: null, newNo, text: line.text });
        newNo += 1;
      } else if (line.op === "-") {
        rows.push({ key, op: "-", oldNo, newNo: null, text: line.text });
        oldNo += 1;
      } else {
        rows.push({ key, op: " ", oldNo, newNo, text: line.text });
        oldNo += 1;
        newNo += 1;
      }
    });
  });
  return rows;
}

const SR_OP: Record<Row["op"], string> = { "+": "added", "-": "removed", " ": "", "@": "" };

/** Unified diff of one file from the structured diff format (13 §2.15). */
export function DiffFileView({ file }: { file: DiffFile }) {
  const rows = rowsFor(file.hunks);
  return (
    <section
      aria-label={`Changes in ${file.path}`}
      className="overflow-hidden rounded-md border border-ide-border"
    >
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-ide-border bg-ide-panel px-3 py-2 text-xs">
        <span className="font-mono text-ide-foreground">
          {file.old_path && file.old_path !== file.path
            ? `${file.old_path} → ${file.path}`
            : file.path}
        </span>
        <span className="text-ide-muted capitalize">{file.status}</span>
        <span className="tabular ml-auto">
          <span className="text-[#6ee7a0]">+{file.additions}</span>{" "}
          <span className="text-[#fca5a5]">−{file.deletions}</span>
        </span>
      </header>
      {file.binary ? (
        <p className="px-3 py-4 text-sm text-ide-muted">Binary file; no text diff.</p>
      ) : rows.length === 0 ? (
        <p className="px-3 py-4 text-sm text-ide-muted">No line changes.</p>
      ) : (
        <div className="ide-scroll overflow-x-auto">
          <table className="w-full border-collapse font-mono text-[12.5px] leading-5">
            <thead className="sr-only">
              <tr>
                <th scope="col">Old line</th>
                <th scope="col">New line</th>
                <th scope="col">Change</th>
                <th scope="col">Text</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={row.key}
                  className={cn(
                    row.op === "+" && "bg-ide-add/35",
                    row.op === "-" && "bg-ide-del/40",
                    row.op === "@" && "bg-ide-raised text-ide-muted",
                  )}
                >
                  <td className="w-12 border-r border-ide-border px-2 text-right text-ide-muted select-none">
                    {row.oldNo ?? ""}
                  </td>
                  <td className="w-12 border-r border-ide-border px-2 text-right text-ide-muted select-none">
                    {row.newNo ?? ""}
                  </td>
                  <td className="w-5 px-1 text-center text-ide-muted select-none">
                    {row.op === "@" ? "" : row.op}
                    {SR_OP[row.op] ? <span className="sr-only">{SR_OP[row.op]}</span> : null}
                  </td>
                  <td className="px-2 whitespace-pre">{row.text}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
