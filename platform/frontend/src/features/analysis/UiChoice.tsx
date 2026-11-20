import { Check, LayoutTemplate, Loader2, MonitorSmartphone, Route } from "lucide-react";
import { type ReactNode, useState } from "react";

import { ProblemAlert, Skeleton } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/field";
import {
  type AppModel,
  screenshotUrl,
  type SourceScreenshots,
  type UiChoice,
  type UiLayout,
  useUiLayouts,
} from "@/features/analysis/queries";
import { cn } from "@/lib/utils";

/** What a preview shows of this application: its areas and its main record's fields. No value
 * is invented: where data would be, the preview draws a neutral bar. */
interface Content {
  areas: string[];
  record: string;
  columns: string[];
}

const HIDDEN = new Set([
  "id",
  "created_at",
  "updated_at",
  "deleted_at",
  "password",
  "remember_token",
]);

function contentOf(model: AppModel): Content {
  const areas = model.modules
    .filter((m) => m.element_ids.some((id) => id.startsWith("EP-")))
    .map((m) => m.name);
  const entity =
    model.entities.find((e) => !e.table.startsWith("user")) ?? model.entities[0] ?? null;
  const columns = (entity?.fields ?? [])
    .map((f) => f.name)
    .filter((name) => !HIDDEN.has(name) && !name.endsWith("_id"))
    .slice(0, 4);
  return { areas, record: entity?.name ?? areas[0] ?? "Record", columns };
}

function Bar({ className }: { className?: string }) {
  return <span aria-hidden="true" className={cn("block h-1.5 rounded bg-muted", className)} />;
}

function Table({ columns }: { columns: string[] }) {
  return (
    <div className="rounded border border-border">
      <div className="flex gap-2 border-b border-border px-2 py-1">
        {columns.map((c) => (
          <span key={c} className="flex-1 truncate text-[9px] font-semibold text-muted-foreground">
            {c}
          </span>
        ))}
      </div>
      {[0, 1, 2].map((row) => (
        <div key={row} className="flex gap-2 px-2 py-1.5">
          {columns.map((c) => (
            <Bar key={c} className="flex-1" />
          ))}
        </div>
      ))}
    </div>
  );
}

function Nav({ areas, vertical }: { areas: string[]; vertical: boolean }) {
  return (
    <ul className={cn("flex gap-1", vertical ? "flex-col" : "flex-row flex-wrap")}>
      {areas.map((area, i) => (
        <li
          key={area}
          className={cn(
            "truncate rounded px-1.5 py-0.5 text-[9px]",
            i === 0 ? "bg-accent/15 font-semibold text-accent" : "text-muted-foreground",
          )}
        >
          {area}
        </li>
      ))}
    </ul>
  );
}

/** A miniature of a layout, filled with this application's areas and fields. */
export function LayoutPreview({ layout, content }: { layout: string; content: Content }) {
  const { areas, record, columns } = content;
  const cols = columns.length > 0 ? columns : [record];
  const frame = "flex h-40 overflow-hidden rounded-md border border-border bg-background text-left";
  if (layout === "topnav") {
    return (
      <div className={cn(frame, "flex-col")}>
        <div className="flex items-center gap-2 border-b border-border px-2 py-1">
          <span className="size-3 rounded bg-accent" aria-hidden="true" />
          <Nav areas={areas} vertical={false} />
        </div>
        <div className="mx-auto grid w-4/5 grid-cols-3 gap-1.5 p-2">
          {[0, 1, 2].map((card) => (
            <div key={card} className="space-y-1 rounded border border-border p-1.5">
              <span className="block truncate text-[9px] font-semibold">{record}</span>
              {cols.slice(0, 3).map((c) => (
                <Bar key={c} />
              ))}
            </div>
          ))}
        </div>
      </div>
    );
  }
  if (layout === "split") {
    return (
      <div className={frame}>
        <div className="w-6 space-y-1 border-r border-border p-1" aria-hidden="true">
          {areas.map((a) => (
            <span key={a} className="block size-3 rounded bg-muted" />
          ))}
        </div>
        <div className="w-1/3 space-y-2 border-r border-border p-1.5">
          <span className="block text-[9px] font-semibold">{areas[0] ?? record}</span>
          {[0, 1, 2, 3].map((item) => (
            <div key={item} className={cn("space-y-1 rounded p-1", item === 0 && "bg-accent/10")}>
              <Bar className="w-4/5" />
              <Bar className="w-1/2" />
            </div>
          ))}
        </div>
        <div className="flex-1 space-y-1.5 p-2">
          <span className="block text-[9px] font-semibold">{record}</span>
          {cols.map((c) => (
            <div key={c} className="flex items-center gap-2">
              <span className="w-16 truncate text-[9px] text-muted-foreground">{c}</span>
              <Bar className="flex-1" />
            </div>
          ))}
        </div>
      </div>
    );
  }
  const sidebar = (
    <div className="w-1/4 space-y-2 border-r border-border bg-muted/40 p-1.5">
      <span className="block size-3 rounded bg-accent" aria-hidden="true" />
      <Nav areas={layout === "dashboard" ? ["Home", ...areas] : areas} vertical />
    </div>
  );
  return (
    <div className={frame}>
      {sidebar}
      <div className="flex flex-1 flex-col">
        <div className="flex items-center justify-between border-b border-border px-2 py-1">
          <span className="text-[9px] font-semibold">
            {layout === "dashboard" ? "Home" : (areas[0] ?? record)}
          </span>
          <span className="h-2 w-10 rounded bg-muted" aria-hidden="true" />
        </div>
        <div className="space-y-1.5 p-2">
          {layout === "dashboard" ? (
            <div className="grid grid-cols-3 gap-1">
              {areas.slice(0, 3).map((a) => (
                <div key={a} className="rounded border border-border p-1">
                  <span className="block truncate text-[9px] text-muted-foreground">{a}</span>
                  <Bar className="mt-1 w-1/2" />
                </div>
              ))}
            </div>
          ) : null}
          <Table columns={cols} />
        </div>
      </div>
    </div>
  );
}

function Option({
  selected,
  onSelect,
  title,
  summary,
  children,
}: {
  selected: boolean;
  onSelect: () => void;
  title: string;
  summary: string;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      onClick={onSelect}
      className={cn(
        "space-y-2 rounded-lg border p-3 text-left transition-colors",
        selected ? "border-accent ring-2 ring-accent/40" : "border-border hover:border-accent/60",
      )}
    >
      <span className="flex items-center justify-between gap-2">
        <span className="font-semibold">{title}</span>
        {selected ? <Check aria-hidden="true" className="size-4 text-accent" /> : null}
      </span>
      {children}
      <span className="block text-xs text-muted-foreground">{summary}</span>
    </button>
  );
}

/** The source's pages as they are: what "keep the same UI" rebuilds, with the screenshot the
 * analysis took of each page it could open. */
function SamePreview({
  model,
  shots,
  projectId,
}: {
  model: AppModel;
  shots: SourceScreenshots | undefined;
  projectId: string;
}) {
  const screens = model.screens ?? [];
  const navigation = (model.layouts ?? []).flatMap((l) => l.navigation.map((n) => n.label));
  const pictures = new Map(
    (shots?.pages ?? []).flatMap((p) => (p.artifact_id ? [[p.key, p.artifact_id] as const] : [])),
  );
  if (screens.length === 0) {
    return (
      <p className="flex h-40 items-center rounded-md border border-dashed border-border p-3 text-xs text-muted-foreground">
        The source renders no pages of its own; its screens are built from its use cases in a plain
        layout.
      </p>
    );
  }
  return (
    <div className="max-h-96 space-y-1.5 overflow-y-auto rounded-md border border-border p-2 text-xs">
      {navigation.length > 0 ? (
        <p className="text-muted-foreground">Navigation: {navigation.join(" · ")}</p>
      ) : null}
      <ul className="space-y-2">
        {screens.map((s) => {
          const picture = pictures.get(s.id);
          return (
            <li key={s.id} className="space-y-1">
              <span className="font-semibold">{s.name}</span>{" "}
              <span className="font-mono text-[10px] text-muted-foreground">{s.template}</span>
              {s.fields.length > 0 ? (
                <span className="block text-muted-foreground">
                  {s.fields.map((f) => f.label ?? f.name).join(", ")}
                </span>
              ) : null}
              {picture ? (
                <img
                  src={screenshotUrl(projectId, picture)}
                  alt={`The ${s.name} page as the source shows it`}
                  loading="lazy"
                  className="w-full rounded border border-border"
                />
              ) : null}
            </li>
          );
        })}
      </ul>
      {shots?.status === "not_taken" && shots.reason ? (
        <p className="text-muted-foreground">No screenshots: {shots.reason}.</p>
      ) : null}
    </div>
  );
}

/** 15 §4 preservation: the person decides, on this application's own screens, whether the
 * migrated UI stays as it is or is redesigned in one of the layouts. */
export function UiChoicePanel({
  model,
  shots,
  projectId,
  pending,
  error,
  onStart,
  onCancel,
}: {
  model: AppModel;
  shots: SourceScreenshots | undefined;
  projectId: string;
  pending: boolean;
  error: unknown;
  onStart: (choice: UiChoice) => void;
  onCancel: () => void;
}) {
  const layouts = useUiLayouts();
  const [choice, setChoice] = useState<UiChoice | null>(null);
  const content = contentOf(model);
  const items: UiLayout[] = layouts.query.data?.items ?? [];
  return (
    <Card className="space-y-4">
      <div>
        <h2 className="flex items-center gap-2 text-lg font-semibold">
          <MonitorSmartphone aria-hidden="true" className="size-5 text-accent" /> How should the
          migrated application look?
        </h2>
        <p className="text-sm text-muted-foreground">
          The backend answers exactly as the source does either way. Keep the pages as they are, or
          redesign them in a modern layout; every field and action stays.
        </p>
      </div>
      <div role="radiogroup" aria-label="UI of the migrated application" className="space-y-3">
        <Option
          selected={choice?.mode === "same"}
          onSelect={() => {
            setChoice({ mode: "same" });
          }}
          title="Keep the same UI"
          summary="Rebuild each page as the source shows it: the same navigation, structure, field order, labels and actions, in React."
        >
          <SamePreview model={model} shots={shots} projectId={projectId} />
        </Option>
        <div>
          <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold">
            <LayoutTemplate aria-hidden="true" className="size-4 text-accent" /> Or modernize it in
            a layout
          </h3>
          {layouts.query.isPending && layouts.served !== "missing" ? (
            <Skeleton className="h-48" />
          ) : null}
          {layouts.query.isError ? <ProblemAlert error={layouts.query.error} /> : null}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {items.map((layout) => (
              <Option
                key={layout.id}
                selected={choice?.mode === "modernize" && choice.layout === layout.id}
                onSelect={() => {
                  setChoice({ mode: "modernize", layout: layout.id });
                }}
                title={layout.name}
                summary={layout.summary}
              >
                <LayoutPreview layout={layout.id} content={content} />
              </Option>
            ))}
          </div>
        </div>
      </div>
      {error ? <ProblemAlert error={error} /> : null}
      <div className="flex justify-end gap-2">
        <Button variant="outline" onClick={onCancel} disabled={pending}>
          Cancel
        </Button>
        <Button
          onClick={() => {
            if (choice) onStart(choice);
          }}
          disabled={choice === null || pending}
        >
          {pending ? (
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          ) : (
            <Route aria-hidden="true" className="size-4" />
          )}
          Start migration
        </Button>
      </div>
    </Card>
  );
}
