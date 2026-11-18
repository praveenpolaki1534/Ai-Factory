import { ChevronDown, Scale } from "lucide-react";
import { type ReactNode, useId, useMemo, useState } from "react";

import { SizeBadge, TierBadge } from "@/features/scope/badges";
import type { ScopeItem } from "@/features/scope/queries";
import {
  type Choices,
  choiceOf,
  complexityNote,
  count,
  effort,
  inPhase,
  type ModuleInfo,
  type PhaseGroup,
  phaseGroups,
  phaseName,
  type ReleaseTotal,
  summaryLine,
} from "@/features/scope/scope-totals";
import { formatUsdNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

export interface PhasePanelProps {
  items: readonly ScopeItem[];
  modules: readonly ModuleInfo[];
  choices: Choices;
  /** The release being decided: 1 before approval, the next one to build after. */
  phase: number;
  readOnly: boolean;
  onToggle: (item: ScopeItem, include: boolean) => void;
  onToggleGroup: (items: readonly ScopeItem[], include: boolean) => void;
  /** What this phase comes to with the current choices; null when it has no feature. */
  phaseTotal: ReleaseTotal | null;
  /** Under the list: saving the choices, when the page does not save them with the approval. */
  children?: ReactNode;
}

/**
 * "Build now or later?": the complex features (size L, or optional extras) of the releases not
 * built yet, each with a checkbox that builds it in this phase. Unticked, a feature waits for a
 * later release. The person decides what the phase costs before any token is spent.
 */
export function PhasePanel({
  items,
  modules,
  choices,
  phase,
  readOnly,
  onToggle,
  onToggleGroup,
  phaseTotal,
  children,
}: PhasePanelProps) {
  const headingId = useId();
  const [open, setOpen] = useState(true);
  const groups = useMemo(() => phaseGroups(items, phase), [items, phase]);
  const names = useMemo(() => new Map(modules.map((m) => [m.key, m.name])), [modules]);
  if (groups.length === 0) return null;
  const all = groups.flatMap((group) => group.items);
  const ticked = all.filter((item) => inPhase(choiceOf(choices, item), phase)).length;

  return (
    <section
      aria-labelledby={headingId}
      className="overflow-hidden rounded-xl border border-accent/35 bg-card shadow-sm"
    >
      <div className="flex flex-wrap items-start gap-3 p-4 md:p-5">
        <span
          aria-hidden="true"
          className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent"
        >
          <Scale className="size-5" />
        </span>
        <div className="min-w-0 flex-1 basis-72 space-y-1">
          <h2 id={headingId} className="text-lg font-semibold">
            Complex features: build now or later?
          </h2>
          <p className="max-w-3xl text-sm text-muted-foreground">
            {`These ${count(all.length, "feature")} take the most work: workflows across several screens, integrations and AI. Tick the ones to build in this phase (${phaseName(phase)}); the rest wait for a later release. `}
            <span className="tabular">{`${String(ticked)} of ${String(all.length)} ticked.`}</span>
          </p>
        </div>
        <div className="flex shrink-0 items-start gap-2">
          <p
            className="tabular rounded-lg border border-border px-2.5 py-1.5 text-xs"
            aria-live="polite"
          >
            <span className="block font-medium">This phase</span>
            <span className="block text-muted-foreground">
              {phaseTotal ? summaryLine(phaseTotal) : "No features yet"}
            </span>
          </p>
          <button
            type="button"
            aria-expanded={open}
            onClick={() => {
              setOpen((value) => !value);
            }}
            className="inline-flex h-8 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            {open ? "Hide" : "Show"}
            <ChevronDown
              aria-hidden="true"
              className={cn("size-3.5 transition-transform", open && "rotate-180")}
            />
          </button>
        </div>
      </div>
      {open ? (
        <div className="divide-y divide-border border-t border-border">
          {groups.map((group, index) => (
            <GroupSection
              key={group.key}
              group={group}
              // This phase and the release after it are what most people decide on.
              initiallyOpen={index < 2}
              choices={choices}
              phase={phase}
              names={names}
              readOnly={readOnly}
              onToggle={onToggle}
              onToggleGroup={onToggleGroup}
            />
          ))}
        </div>
      ) : null}
      {children}
    </section>
  );
}

interface GroupProps {
  group: PhaseGroup;
  initiallyOpen: boolean;
  choices: Choices;
  phase: number;
  names: ReadonlyMap<string, string>;
  readOnly: boolean;
  onToggle: (item: ScopeItem, include: boolean) => void;
  onToggleGroup: (items: readonly ScopeItem[], include: boolean) => void;
}

function GroupSection({
  group,
  initiallyOpen,
  choices,
  phase,
  names,
  readOnly,
  onToggle,
  onToggleGroup,
}: GroupProps) {
  const [open, setOpen] = useState(initiallyOpen);
  const listId = useId();
  const ticked = group.items.filter((item) => inPhase(choiceOf(choices, item), phase)).length;
  const state = ticked === 0 ? "none" : ticked === group.items.length ? "all" : "some";
  return (
    <div>
      <div className="flex items-center gap-3 bg-muted/40 px-4 py-2">
        <input
          type="checkbox"
          className="size-4 shrink-0 accent-[#2563EB]"
          aria-label={`Build all of "${group.label}" in this phase`}
          checked={state === "all"}
          ref={(element) => {
            if (element) element.indeterminate = state === "some";
          }}
          disabled={readOnly}
          onChange={(e) => {
            onToggleGroup(group.items, e.target.checked);
          }}
        />
        <button
          type="button"
          aria-expanded={open}
          aria-controls={listId}
          onClick={() => {
            setOpen((value) => !value);
          }}
          className="flex min-w-0 flex-1 items-center justify-between gap-3 text-left"
        >
          <span className="text-sm font-medium">{group.label}</span>
          <span className="tabular flex shrink-0 items-center gap-1 text-xs text-muted-foreground">
            {`${String(ticked)}/${String(group.items.length)} in this phase`}
            <ChevronDown
              aria-hidden="true"
              className={cn("size-3.5 transition-transform", open && "rotate-180")}
            />
          </span>
        </button>
      </div>
      {open ? (
        <ul id={listId} className="divide-y divide-border">
          {group.items.map((item) => (
            <PhaseRow
              key={item.id}
              item={item}
              checked={inPhase(choiceOf(choices, item), phase)}
              module={names.get(item.module_key) ?? item.module_key}
              readOnly={readOnly}
              onToggle={onToggle}
            />
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function PhaseRow({
  item,
  checked,
  module,
  readOnly,
  onToggle,
}: {
  item: ScopeItem;
  checked: boolean;
  module: string;
  readOnly: boolean;
  onToggle: (item: ScopeItem, include: boolean) => void;
}) {
  const id = useId();
  const size = effort(item.size);
  return (
    <li className={cn("flex items-start gap-3 px-4 py-2.5", checked && "bg-accent-soft/40")}>
      <input
        id={id}
        type="checkbox"
        className="mt-0.5 size-4 shrink-0 accent-[#2563EB]"
        checked={checked}
        disabled={readOnly}
        // The feature list below has the feature's own checkbox (selected or not): this one says
        // what it decides.
        aria-label={`Build ${item.title} in this phase`}
        aria-describedby={`${id}-note`}
        onChange={(e) => {
          onToggle(item, e.target.checked);
        }}
      />
      <div className="min-w-0 flex-1">
        <label htmlFor={id} className={cn("text-sm font-medium", !readOnly && "cursor-pointer")}>
          {item.title}
        </label>
        <p id={`${id}-note`} className="text-xs text-muted-foreground">
          {`${module} · ${complexityNote(item)} · ~${count(size.tasks, "task")}, ~${formatUsdNumber(size.costUsd)}`}
        </p>
        {item.rationale ? (
          <p className="line-clamp-2 text-xs text-muted-foreground/90 sm:line-clamp-1">
            {item.rationale}
          </p>
        ) : null}
      </div>
      <div className="hidden shrink-0 items-center gap-1.5 sm:flex">
        <TierBadge tier={item.tier} />
        <SizeBadge size={item.size} />
      </div>
    </li>
  );
}
