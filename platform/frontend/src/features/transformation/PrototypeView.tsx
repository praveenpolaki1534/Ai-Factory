import { ExternalLink } from "lucide-react";
import { useId, useState } from "react";

import { ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Card, Field, Select } from "@/components/ui/field";
import {
  type PrototypeLook,
  prototypePageUrl,
  STATUS_LABEL,
  usePrototype,
} from "@/features/transformation/queries";
import { cn } from "@/lib/utils";

/** A figure of the summary (the API types it loosely). */
function count(value: unknown): number {
  return typeof value === "number" ? value : 0;
}

type Show = "proposed" | "current" | "both";
const SHOWS: readonly { value: Show; label: string }[] = [
  { value: "proposed", label: "Proposed" },
  { value: "current", label: "As it is" },
  { value: "both", label: "Side by side" },
];
const LAYOUT_LABEL: Record<string, string> = { sidebar: "Sidebar", topnav: "Top navigation" };
const CHANGE_TONE: Record<string, Tone> = {
  proposed: "idle",
  approved: "ok",
  rejected: "fail",
  deferred: "warn",
};

/**
 * The prototype of a dossier version (docs 18 §4.8): the application as it is, read from its
 * code, beside the application as proposed. Each is one HTML document the backend draws in the
 * starter kit's own CSS, shown in a sandboxed frame: it runs no script, and a person moves
 * between screens by following its links. Deciding on a screen change redraws the proposal.
 */
export function PrototypeView({
  projectId,
  version,
  onOpenItem,
}: {
  projectId: string;
  version: number;
  /** Open a screen change among the items, to approve or reject it. */
  onOpenItem: (key: string) => void;
}) {
  const prototype = usePrototype(projectId, version);
  const [show, setShow] = useState<Show>("proposed");
  const [style, setStyle] = useState<string | null>(null);
  const [layout, setLayout] = useState("sidebar");
  const group = useId();
  const data = prototype.data;

  if (prototype.isPending) return <Skeleton className="h-96 w-full" />;
  if (prototype.isError) {
    return <ProblemAlert error={prototype.error} onRetry={() => void prototype.refetch()} />;
  }
  if (!data) return null;
  const chosen = style ?? data.style;
  const look: PrototypeLook | undefined = data.styles.find((s) => s.key === chosen);
  // The proposal is redrawn when a decision changes which screen changes stand.
  const standing = data.changes
    .filter((c) => c.shown)
    .map((c) => c.key)
    .join(",");
  const frame = (variant: "current" | "proposed", title: string) => (
    <figure className="min-w-0 space-y-1">
      <figcaption className="flex items-center gap-2 text-sm font-medium">
        {title}
        <a
          className="ml-auto inline-flex items-center gap-1 text-xs font-normal text-accent hover:underline"
          href={prototypePageUrl(projectId, version, { variant, style: chosen, layout })}
          target="_blank"
          rel="noreferrer noopener"
        >
          <ExternalLink aria-hidden="true" className="size-3.5" /> Open in a new tab
        </a>
      </figcaption>
      <iframe
        key={`${variant}:${chosen}:${layout}:${standing}`}
        title={title}
        src={prototypePageUrl(projectId, version, { variant, style: chosen, layout })}
        sandbox=""
        loading="lazy"
        className="h-[32rem] w-full rounded-lg border border-border bg-white"
      />
    </figure>
  );

  return (
    <section aria-label="Prototype" className="space-y-4">
      <Card className="space-y-3">
        <h2 className="text-lg font-semibold">Prototype</h2>
        <p className="text-sm text-muted-foreground">
          A clickable sketch with made-up sample data. “As it is” shows the application’s structure
          read from its code, in a plain look: its real pages are the screenshots on the Source
          Analysis page. “Proposed” applies the screen changes you have not rejected or deferred.
          {data.summary.approximate
            ? " This stack is not read in detail, so the screens are its declared routes with placeholder columns."
            : ""}
        </p>
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {(
            [
              ["Screens today", data.summary.screens_today],
              ["Screens proposed", data.summary.screens_proposed],
              ["New", data.summary.new],
              ["Changed", data.summary.changed],
              ["Removed", data.summary.removed],
            ] as const
          ).map(([label, value]) => (
            <div key={label} className="rounded-lg border border-border px-3 py-2">
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="text-lg font-semibold tabular-nums">{count(value)}</dd>
            </div>
          ))}
        </dl>
        <div className="flex flex-wrap items-end gap-3">
          <fieldset>
            <legend className="mb-1 text-sm font-medium">Show</legend>
            <div className="flex gap-1">
              {SHOWS.map((option) => (
                <label
                  key={option.value}
                  className={cn(
                    "cursor-pointer rounded-md border px-3 py-1.5 text-sm",
                    show === option.value
                      ? "border-accent bg-accent-soft font-medium text-accent"
                      : "border-border text-muted-foreground hover:text-foreground",
                  )}
                >
                  <input
                    type="radio"
                    className="sr-only"
                    name={group}
                    checked={show === option.value}
                    onChange={() => {
                      setShow(option.value);
                    }}
                  />
                  {option.label}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="w-56">
            <Field label="UI style of the proposal">
              {(props) => (
                <Select
                  {...props}
                  value={chosen}
                  onChange={(e) => {
                    setStyle(e.target.value);
                  }}
                >
                  {data.styles.map((s) => (
                    <option key={s.key} value={s.key}>
                      {s.name}
                      {s.key === data.style ? " (the project's)" : ""}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
          <div className="w-44">
            <Field label="Layout">
              {(props) => (
                <Select
                  {...props}
                  value={layout}
                  onChange={(e) => {
                    setLayout(e.target.value);
                  }}
                >
                  {data.layouts.map((value) => (
                    <option key={value} value={value}>
                      {LAYOUT_LABEL[value] ?? value}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
        </div>
        {look ? (
          <p className="text-sm text-muted-foreground">
            {look.name}: {look.summary}
            {look.approximate ? " A browser can only approximate this style." : ""}
          </p>
        ) : null}
      </Card>

      <div className={cn("grid gap-4", show === "both" ? "grid-cols-1 xl:grid-cols-2" : "")}>
        {show !== "proposed" ? frame("current", "The application as it is") : null}
        {show !== "current" ? frame("proposed", "The application as proposed") : null}
      </div>

      <Card className="space-y-2">
        <h3 className="font-semibold">Screen changes</h3>
        {data.changes.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            Nothing in this study changes a screen: the proposal is the application as it is, in the
            chosen style.
          </p>
        ) : (
          <ul className="divide-y divide-border">
            {data.changes.map((change) => (
              <li key={change.key} className="flex flex-wrap items-center gap-2 py-2 text-sm">
                <button
                  type="button"
                  className="min-w-0 flex-1 text-left hover:underline"
                  onClick={() => {
                    onOpenItem(change.key);
                  }}
                >
                  <span className="font-mono text-xs text-muted-foreground">{change.key}</span>{" "}
                  {change.title}
                </button>
                {change.source ? (
                  <span className="text-xs text-muted-foreground">for {change.source}</span>
                ) : null}
                <StatusBadge
                  tone={CHANGE_TONE[change.status] ?? "idle"}
                  label={STATUS_LABEL[change.status] ?? change.status}
                />
                {change.shown ? null : (
                  <span className="text-xs text-muted-foreground">not in the proposal</span>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </section>
  );
}
