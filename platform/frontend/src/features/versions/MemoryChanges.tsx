/**
 * How the project memory differs between two checkpoints (FR-MEM-05, 13 §2.16; backend P9 slice
 * 10): the summaries, conventions, decisions and notes agents read, added, removed or changed. A
 * restore brings the memory of its checkpoint back, so this is what a restore would change too.
 */
import { type Schemas } from "@/api/http";

type MemoryCompare = Schemas["MemoryCompareOut"];

const STATUS: Record<MemoryCompare["changes"][number]["status"], string> = {
  added: "text-success",
  removed: "text-destructive",
  changed: "text-amber-700 dark:text-amber-400",
};

export function MemoryChanges({ memory }: { memory: MemoryCompare | null | undefined }) {
  if (memory === undefined) return null;
  if (memory === null) {
    return (
      <p className="text-xs text-muted-foreground">
        The project memory of one of these points is not recorded, so it cannot be compared.
      </p>
    );
  }
  const total = memory.added + memory.removed + memory.changed;
  return (
    <section aria-label="Memory changes" className="space-y-1">
      <p className="font-medium">
        Project memory:{" "}
        {total === 0 ? (
          <span className="font-normal text-muted-foreground">no differences</span>
        ) : (
          <span className="font-normal">
            {memory.added} added, {memory.changed} changed, {memory.removed} removed
            <span className="text-muted-foreground">, {memory.unchanged} the same</span>
          </span>
        )}
      </p>
      {memory.changes.length > 0 ? (
        <ul className="max-h-64 space-y-1 overflow-y-auto text-xs">
          {memory.changes.map((change) => (
            <li key={`${change.kind}:${change.scope_key}`}>
              <details>
                <summary className="cursor-pointer">
                  <span className={STATUS[change.status]}>{change.status}</span>{" "}
                  <span className="font-mono">
                    {change.kind}
                    {change.scope_key ? ` · ${change.scope_key}` : ""}
                  </span>
                </summary>
                <div className="mt-1 grid gap-2 sm:grid-cols-2">
                  {change.before ? (
                    <Entry
                      label={`Before (v${String(change.before.version)})`}
                      entry={change.before}
                    />
                  ) : null}
                  {change.after ? (
                    <Entry
                      label={`After (v${String(change.after.version)})`}
                      entry={change.after}
                    />
                  ) : null}
                </div>
              </details>
            </li>
          ))}
        </ul>
      ) : null}
      {memory.truncated ? (
        <p className="text-xs text-muted-foreground">
          Only the first changes are listed; the counts are complete.
        </p>
      ) : null}
    </section>
  );
}

function Entry({
  label,
  entry,
}: {
  label: string;
  entry: NonNullable<MemoryCompare["changes"][number]["before"]>;
}) {
  return (
    <div>
      <p className="text-muted-foreground">{label}</p>
      <pre className="max-h-48 overflow-auto rounded bg-muted p-2 whitespace-pre-wrap">
        {entry.content}
        {entry.content_truncated ? "\n…" : ""}
      </pre>
    </div>
  );
}
