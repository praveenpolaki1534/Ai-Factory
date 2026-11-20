import { AlertTriangle, ArrowRightLeft, GripVertical, Lock, Scale, Search, X } from "lucide-react";
import {
  memo,
  type ReactNode,
  useCallback,
  useDeferredValue,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";

import { toast } from "@/components/toast-store";
import { Input, Select } from "@/components/ui/field";
import { Popover } from "@/components/ui/popover";
import { PRIORITY_LABEL } from "@/features/requirements/labels";
import { SizeBadge, TierBadge } from "@/features/scope/badges";
import { FeatureDetails } from "@/features/scope/parts";
import type { ScopeItem } from "@/features/scope/queries";
import {
  type BoardColumn,
  boardColumns,
  boardFiltered,
  type BoardFilter,
  type ColumnKey,
  columnOf,
  type MoveRules,
  moveBlocked,
  NO_BOARD_FILTER,
  NOT_PLANNED,
} from "@/features/scope/scope-board";
import {
  type Choice,
  type Choices,
  choiceOf,
  complexityNote,
  isComplex,
  type ModuleInfo,
  phaseCount,
  phaseSizeNote,
  priorityOptions,
  summaryLine,
  TIER_FILTERS,
} from "@/features/scope/scope-totals";
import { cn } from "@/lib/utils";

export interface ScopeBoardProps {
  items: readonly ScopeItem[];
  modules: readonly ModuleInfo[];
  choices: Choices;
  readOnly: boolean;
  /** After approval: features move only between the releases no build has started. */
  approved: boolean;
  /** Releases 1..n are built or being built. */
  lockedThrough: number;
  onMove: (item: ScopeItem, target: ColumnKey) => void;
  /** Before approval, a feature's priority can change in its details. */
  onChoice?: (item: ScopeItem, patch: Partial<Choice>) => void;
  /** Shown in a release column's header, such as the button that builds it. */
  columnAction?: (release: number) => ReactNode;
  /** Open this feature's details (a feature request's outcome); `at` opens it again. */
  focus?: { id: string; at: number } | null;
}

/**
 * The product scope as a board: one column per release, release 1 (the MVP) first, then the
 * features nobody planned. A feature moves by dragging its card, or with its "Move to" menu (the
 * keyboard and touch way); its card opens its details. Complex features (large ones and optional
 * extras) carry a marker, and a filter shows only them.
 */
export function ScopeBoard({
  items,
  modules,
  choices,
  readOnly,
  approved,
  lockedThrough,
  onMove,
  onChoice,
  columnAction,
  focus = null,
}: ScopeBoardProps) {
  const [filter, setFilter] = useState<BoardFilter>(NO_BOARD_FILTER);
  const shown = useDeferredValue(filter);
  const columns = useMemo(
    () => boardColumns(items, choices, modules, shown, lockedThrough),
    [items, choices, modules, shown, lockedThrough],
  );
  const names = useMemo(() => new Map(modules.map((m) => [m.key, m.name])), [modules]);
  const byId = useMemo(() => new Map(items.map((item) => [item.id, item])), [items]);
  const rules: MoveRules = useMemo(() => ({ approved, lockedThrough }), [approved, lockedThrough]);
  const [dragging, setDragging] = useState<string | null>(null);
  const [over, setOver] = useState<ColumnKey | null>(null);
  const [open, setOpen] = useState<string | null>(focus?.id ?? null);
  const [announcement, setAnnouncement] = useState("");
  // A feature request's outcome shows the feature it added or changed (each time it is asked).
  const [shownFocus, setShownFocus] = useState(focus);
  if (focus !== shownFocus) {
    setShownFocus(focus);
    if (focus) setOpen(focus.id);
  }

  const move = useCallback(
    (item: ScopeItem, target: ColumnKey) => {
      const blocked = moveBlocked(item, choiceOf(choices, item), target, rules);
      if (blocked) {
        toast.error(`${item.title} cannot move there`, blocked);
        return;
      }
      onMove(item, target);
      const where = columns.find((c) => c.key === target)?.title ?? "";
      setAnnouncement(`${item.title} moved to ${where}.`);
    },
    [choices, rules, onMove, columns],
  );

  const draggedItem = dragging ? byId.get(dragging) : undefined;
  const openItem = open ? byId.get(open) : undefined;
  const total = items.length;
  const visible = columns.reduce((sum, column) => sum + column.items.length, 0);

  return (
    <section aria-label="Phase board" className="space-y-3">
      <BoardToolbar
        filter={filter}
        modules={modules}
        onChange={setFilter}
        summary={boardFiltered(filter) ? `${String(visible)} of ${String(total)} features` : null}
      />
      <p className="sr-only" aria-live="polite">
        {announcement}
      </p>
      <div className="-mx-1 flex snap-x gap-3 overflow-x-auto px-1 pb-3">
        {columns.map((column) => (
          <Column
            key={column.key}
            column={column}
            names={names}
            choices={choices}
            readOnly={readOnly}
            rules={rules}
            columns={columns}
            highlight={
              over === column.key &&
              draggedItem !== undefined &&
              moveBlocked(draggedItem, choiceOf(choices, draggedItem), column.key, rules) === null
            }
            dragging={dragging}
            action={column.key === NOT_PLANNED ? null : columnAction?.(column.key)}
            onDragOver={(event) => {
              if (!draggedItem) return;
              const blocked = moveBlocked(
                draggedItem,
                choiceOf(choices, draggedItem),
                column.key,
                rules,
              );
              if (blocked !== null) return;
              event.preventDefault();
              event.dataTransfer.dropEffect = "move";
              if (over !== column.key) setOver(column.key);
            }}
            onDragLeave={(event) => {
              const next = event.relatedTarget;
              if (!(next instanceof Node) || !event.currentTarget.contains(next)) setOver(null);
            }}
            onDrop={(event) => {
              event.preventDefault();
              if (draggedItem) move(draggedItem, column.key);
              setDragging(null);
              setOver(null);
            }}
            onDragStart={setDragging}
            onDragEnd={() => {
              setDragging(null);
              setOver(null);
            }}
            onOpen={setOpen}
            onMove={move}
          />
        ))}
      </div>
      {openItem ? (
        <FeatureDrawer
          item={openItem}
          choice={choiceOf(choices, openItem)}
          moduleName={names.get(openItem.module_key) ?? openItem.module_key}
          columns={columns}
          rules={rules}
          readOnly={readOnly}
          approved={approved}
          onClose={() => {
            setOpen(null);
          }}
          onMove={move}
          onChoice={onChoice}
        />
      ) : null}
    </section>
  );
}

function BoardToolbar({
  filter,
  modules,
  onChange,
  summary,
}: {
  filter: BoardFilter;
  modules: readonly ModuleInfo[];
  onChange: (filter: BoardFilter) => void;
  summary: string | null;
}) {
  const tierName = useId();
  return (
    <div className="flex flex-wrap items-center gap-2">
      <label className="relative block w-full sm:w-60">
        <span className="sr-only">Search features</span>
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground"
        />
        <Input
          type="search"
          className="pl-8"
          placeholder="Search features"
          value={filter.q}
          onChange={(e) => {
            onChange({ ...filter, q: e.target.value });
          }}
        />
      </label>
      {/* On a phone the module and "Complex only" share a row, and the tiers take the next. */}
      <label className="min-w-0 flex-1 sm:flex-none">
        <span className="sr-only">Module</span>
        <Select
          className="w-full sm:w-56"
          value={filter.module}
          onChange={(e) => {
            onChange({ ...filter, module: e.target.value });
          }}
        >
          <option value="">All modules</option>
          {modules.map((info) => (
            <option key={info.key} value={info.key}>
              {info.name}
            </option>
          ))}
        </Select>
      </label>
      <label
        className={cn(
          "flex shrink-0 cursor-pointer items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-sm whitespace-nowrap has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
          filter.complexOnly ? "bg-amber-500/10 font-medium" : "bg-card text-muted-foreground",
        )}
      >
        <input
          type="checkbox"
          className="size-3.5 accent-[#d97706]"
          checked={filter.complexOnly}
          onChange={(e) => {
            onChange({ ...filter, complexOnly: e.target.checked });
          }}
        />
        <Scale aria-hidden="true" className="size-3.5" />
        Complex only
      </label>
      <fieldset className="flex w-fit max-w-full rounded-lg border border-border bg-card p-0.5">
        <legend className="sr-only">Tier</legend>
        {TIER_FILTERS.map((tier) => (
          <label
            key={tier.id}
            className={cn(
              "relative flex cursor-pointer items-center rounded-md px-2.5 py-1 text-sm whitespace-nowrap text-muted-foreground hover:text-foreground has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
              filter.tier === tier.id && "bg-muted font-medium text-foreground",
            )}
          >
            <input
              type="radio"
              name={tierName}
              value={tier.id}
              checked={filter.tier === tier.id}
              onChange={() => {
                onChange({ ...filter, tier: tier.id });
              }}
              className="sr-only"
            />
            {tier.label}
          </label>
        ))}
      </fieldset>
      {summary ? (
        <span className="ml-auto flex items-center gap-2 text-xs text-muted-foreground">
          {summary}
          <button
            type="button"
            className="rounded-md px-1.5 py-0.5 hover:bg-muted hover:text-foreground"
            onClick={() => {
              onChange(NO_BOARD_FILTER);
            }}
          >
            Clear filters
          </button>
        </span>
      ) : null}
    </div>
  );
}

interface ColumnProps {
  column: BoardColumn;
  names: ReadonlyMap<string, string>;
  choices: Choices;
  readOnly: boolean;
  rules: MoveRules;
  columns: readonly BoardColumn[];
  highlight: boolean;
  dragging: string | null;
  action: ReactNode;
  onDragOver: (event: React.DragEvent<HTMLElement>) => void;
  onDragLeave: (event: React.DragEvent<HTMLElement>) => void;
  onDrop: (event: React.DragEvent<HTMLElement>) => void;
  onDragStart: (id: string) => void;
  onDragEnd: () => void;
  onOpen: (id: string) => void;
  onMove: (item: ScopeItem, target: ColumnKey) => void;
}

function Column({
  column,
  names,
  choices,
  readOnly,
  rules,
  columns,
  highlight,
  dragging,
  action,
  onDragOver,
  onDragLeave,
  onDrop,
  onDragStart,
  onDragEnd,
  onOpen,
  onMove,
}: ColumnProps) {
  const headingId = useId();
  const mvp = column.key === 1;
  const planned = column.key !== NOT_PLANNED;
  const filtered = column.items.length !== column.features;
  return (
    <section
      aria-labelledby={headingId}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
      className={cn(
        // Phones and tablets scroll the board sideways; a wide screen shares its width out.
        "flex w-[82vw] max-w-[320px] shrink-0 snap-start flex-col rounded-xl border bg-muted/40 transition-shadow sm:w-[288px] lg:w-auto lg:max-w-[420px] lg:min-w-[248px] lg:flex-1",
        mvp ? "border-accent/40 border-t-4 border-t-accent" : "border-border",
        !planned && "border-dashed bg-muted/20",
        highlight && "ring-2 ring-accent",
      )}
    >
      <div className="space-y-1.5 border-b border-border px-3 py-2.5">
        <div className="flex items-center justify-between gap-2">
          <h2 id={headingId} className="flex items-center gap-1.5 text-sm font-semibold">
            {column.locked ? (
              <Lock aria-hidden="true" className="size-3.5 text-muted-foreground" />
            ) : null}
            {column.title}
          </h2>
          <span
            title={(planned ? phaseSizeNote(column.features) : null) ?? undefined}
            className={cn(
              "tabular inline-flex items-center gap-1 rounded-full bg-background px-2 py-0.5 text-xs font-medium whitespace-nowrap",
              planned && phaseSizeNote(column.features)
                ? "text-amber-700 dark:text-amber-400"
                : "text-muted-foreground",
            )}
          >
            {planned && phaseSizeNote(column.features) ? (
              <AlertTriangle aria-hidden="true" className="size-3" />
            ) : null}
            {filtered
              ? `${String(column.items.length)} of ${phaseCount(column.features)}`
              : phaseCount(column.features)}
          </span>
        </div>
        <p className="tabular text-xs text-muted-foreground">
          {planned && column.features > 0
            ? summaryLine({
                features: column.features,
                tasks: column.tasks,
                costUsd: column.costUsd,
              })
            : column.hint}
        </p>
        {action ? <div className="flex pt-0.5">{action}</div> : null}
      </div>
      <ul className="flex min-h-24 flex-1 flex-col gap-2 p-2 lg:max-h-[calc(100vh-19rem)] lg:overflow-y-auto">
        {column.items.length === 0 ? (
          <li className="m-1 rounded-lg border border-dashed border-border px-3 py-6 text-center text-xs text-muted-foreground">
            {filtered
              ? "No feature here matches the filters."
              : readOnly || column.locked
                ? "No features."
                : "Drag features here, or use a card's Move menu."}
          </li>
        ) : (
          column.items.map((item) => (
            <Card
              key={item.id}
              item={item}
              choice={choiceOf(choices, item)}
              module={names.get(item.module_key) ?? item.module_key}
              movable={!readOnly && !column.locked}
              dragging={dragging === item.id}
              rules={rules}
              columns={columns}
              onDragStart={onDragStart}
              onDragEnd={onDragEnd}
              onOpen={onOpen}
              onMove={onMove}
            />
          ))
        )}
      </ul>
    </section>
  );
}

interface CardProps {
  item: ScopeItem;
  choice: Choice;
  module: string;
  movable: boolean;
  dragging: boolean;
  rules: MoveRules;
  columns: readonly BoardColumn[];
  onDragStart: (id: string) => void;
  onDragEnd: () => void;
  onOpen: (id: string) => void;
  onMove: (item: ScopeItem, target: ColumnKey) => void;
}

/** One feature: its title opens its details; drag it, or move it with its menu. */
const Card = memo(function Card({
  item,
  choice,
  module,
  movable,
  dragging,
  rules,
  columns,
  onDragStart,
  onDragEnd,
  onOpen,
  onMove,
}: CardProps) {
  const complex = isComplex(item);
  return (
    <li
      draggable={movable}
      onDragStart={(event) => {
        event.dataTransfer.setData("text/plain", item.id);
        event.dataTransfer.effectAllowed = "move";
        onDragStart(item.id);
      }}
      onDragEnd={onDragEnd}
      className={cn(
        "group rounded-lg border border-border bg-card p-2.5 shadow-sm transition hover:border-accent/50 hover:shadow-md",
        complex && "border-l-4 border-l-amber-500",
        movable && "cursor-grab active:cursor-grabbing",
        dragging && "opacity-40",
      )}
    >
      <div className="flex items-start gap-1.5">
        {movable ? (
          <GripVertical
            aria-hidden="true"
            className="mt-0.5 size-4 shrink-0 text-muted-foreground/60 group-hover:text-muted-foreground"
          />
        ) : null}
        <button
          type="button"
          className="min-w-0 flex-1 text-left text-sm leading-snug font-medium hover:text-accent focus-visible:underline focus-visible:outline-none"
          onClick={() => {
            onOpen(item.id);
          }}
        >
          {item.title}
        </button>
        {movable ? (
          <MoveMenu item={item} choice={choice} rules={rules} columns={columns} onMove={onMove} />
        ) : null}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-1.5 pl-0.5">
        <span className="max-w-full truncate rounded bg-muted px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground">
          {module}
        </span>
        <TierBadge tier={item.tier} />
        <SizeBadge size={item.size} />
        {complex ? (
          <span
            title={complexityNote(item)}
            className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[11px] font-medium text-amber-800 dark:text-amber-300"
          >
            <Scale aria-hidden="true" className="size-3" /> Complex
          </span>
        ) : null}
        <span className="ml-auto text-[11px] text-muted-foreground">
          {PRIORITY_LABEL[choice.priority] ?? choice.priority}
        </span>
      </div>
    </li>
  );
});

function MoveMenu({
  item,
  choice,
  rules,
  columns,
  onMove,
}: {
  item: ScopeItem;
  choice: Choice;
  rules: MoveRules;
  columns: readonly BoardColumn[];
  onMove: (item: ScopeItem, target: ColumnKey) => void;
}) {
  const here = columnOf(choice);
  return (
    <Popover
      label={`Move ${item.title}`}
      className="w-64"
      rootClassName="shrink-0"
      trigger={(props) => (
        <button
          {...props}
          type="button"
          aria-label={`Move ${item.title}`}
          className="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground opacity-70 hover:bg-muted hover:text-foreground group-hover:opacity-100 focus-visible:opacity-100"
        >
          <ArrowRightLeft aria-hidden="true" className="size-3.5" />
        </button>
      )}
    >
      {(close) => (
        <div className="p-1.5">
          <p className="px-2 py-1 text-xs font-medium text-muted-foreground">Move to</p>
          <ul>
            {columns.map((column) => {
              const blocked =
                column.key === here ? null : moveBlocked(item, choice, column.key, rules);
              return (
                <li key={column.key}>
                  <button
                    type="button"
                    disabled={column.key === here || blocked !== null}
                    title={blocked ?? undefined}
                    onClick={() => {
                      close();
                      onMove(item, column.key);
                    }}
                    className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:bg-transparent"
                  >
                    {column.title}
                    {column.key === here ? (
                      <span className="text-xs text-muted-foreground">here</span>
                    ) : column.locked ? (
                      <Lock aria-hidden="true" className="size-3 text-muted-foreground" />
                    ) : null}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </Popover>
  );
}

/** A feature's details beside the board, with its release (and before approval, its priority). */
function FeatureDrawer({
  item,
  choice,
  moduleName,
  columns,
  rules,
  readOnly,
  approved,
  onClose,
  onMove,
  onChoice,
}: {
  item: ScopeItem;
  choice: Choice;
  moduleName: string;
  columns: readonly BoardColumn[];
  rules: MoveRules;
  readOnly: boolean;
  approved: boolean;
  onClose: () => void;
  onMove: (item: ScopeItem, target: ColumnKey) => void;
  onChoice: ((item: ScopeItem, patch: Partial<Choice>) => void) | undefined;
}) {
  const titleId = useId();
  const closeRef = useRef<HTMLButtonElement>(null);
  const here = columnOf(choice);
  const locked = here !== NOT_PLANNED && here <= rules.lockedThrough && rules.approved;
  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <button
        type="button"
        tabIndex={-1}
        aria-label="Close the details"
        className="absolute inset-0 cursor-default bg-black/30"
        onClick={onClose}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="relative flex h-full w-full max-w-md flex-col border-l border-border bg-card shadow-2xl"
      >
        <div className="flex items-start gap-3 border-b border-border p-4">
          <div className="min-w-0 flex-1 space-y-1.5">
            <p className="text-xs font-medium text-muted-foreground">{moduleName}</p>
            <h2 id={titleId} className="text-lg leading-snug font-semibold">
              {item.title}
            </h2>
            <div className="flex flex-wrap items-center gap-1.5">
              <TierBadge tier={item.tier} />
              <SizeBadge size={item.size} />
              {isComplex(item) ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0.5 text-xs font-medium text-amber-800 dark:text-amber-300">
                  <Scale aria-hidden="true" className="size-3" /> {complexityNote(item)}
                </span>
              ) : null}
            </div>
          </div>
          <button
            ref={closeRef}
            type="button"
            aria-label="Close"
            onClick={onClose}
            className="inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <X aria-hidden="true" className="size-4" />
          </button>
        </div>
        <div className="flex-1 space-y-4 overflow-y-auto p-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block space-y-1">
              <span className="text-xs font-medium text-muted-foreground">Phase</span>
              <Select
                value={String(here)}
                disabled={readOnly || locked}
                onChange={(e) => {
                  const value = e.target.value;
                  onMove(item, value === NOT_PLANNED ? NOT_PLANNED : Number(value));
                }}
              >
                {columns.map((column) => (
                  <option
                    key={column.key}
                    value={String(column.key)}
                    disabled={
                      column.key !== here && moveBlocked(item, choice, column.key, rules) !== null
                    }
                  >
                    {column.title}
                  </option>
                ))}
              </Select>
            </label>
            {!approved && onChoice ? (
              <label className="block space-y-1">
                <span className="text-xs font-medium text-muted-foreground">Priority</span>
                <Select
                  value={choice.priority}
                  disabled={readOnly}
                  onChange={(e) => {
                    onChoice(item, { priority: e.target.value });
                  }}
                >
                  {priorityOptions(choice.priority).map((priority) => (
                    <option key={priority} value={priority}>
                      {PRIORITY_LABEL[priority] ?? priority}
                    </option>
                  ))}
                </Select>
              </label>
            ) : null}
          </div>
          {locked ? (
            <p className="text-xs text-muted-foreground">
              This feature&apos;s release is built or being built, so it stays there.
            </p>
          ) : null}
          <FeatureDetails id={`${titleId}-details`} item={item} className="mt-0" />
        </div>
      </div>
    </div>
  );
}
