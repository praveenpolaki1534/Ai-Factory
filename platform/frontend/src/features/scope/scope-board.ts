/**
 * The product scope as a board (`ScopeBoard.tsx`): one column per release, release 1 (the MVP)
 * first, then the features nobody planned. Pure: the columns, filtering, and what may move where,
 * so every rule is unit tested.
 */
import type { ScopeItem } from "@/features/scope/queries";
import {
  type Choice,
  type Choices,
  choiceOf,
  effort,
  filterItems,
  isComplex,
  MAX_RELEASE,
  type ModuleInfo,
  releaseLabel,
  type TierFilter,
} from "@/features/scope/scope-totals";

export const NOT_PLANNED = "none";
export type ColumnKey = number | typeof NOT_PLANNED;
/** A board always shows the MVP and two releases after it: now, next and later. */
export const MIN_RELEASE_COLUMNS = 3;

export interface BoardColumn {
  key: ColumnKey;
  /** `Release 1 (MVP)`, `Release 2`, `Not planned`: also the column's accessible name. */
  title: string;
  hint: string;
  /** The column's cards, filtered and in module order. */
  items: ScopeItem[];
  /** Every feature of the column, whatever the filter: what building it means. */
  features: number;
  tasks: number;
  costUsd: number;
  /** A release a build has delivered or is delivering: nothing moves into it or out of it. */
  locked: boolean;
}

export interface BoardFilter {
  q: string;
  tier: TierFilter;
  /** A module key, or "" for every module. */
  module: string;
  complexOnly: boolean;
}

export const NO_BOARD_FILTER: BoardFilter = { q: "", tier: "all", module: "", complexOnly: false };

export function boardFiltered(filter: BoardFilter): boolean {
  return (
    filter.q.trim() !== "" || filter.tier !== "all" || filter.module !== "" || filter.complexOnly
  );
}

export function columnOf(choice: Choice): ColumnKey {
  return choice.selected ? choice.release : NOT_PLANNED;
}

export function filterBoard(
  items: readonly ScopeItem[],
  filter: BoardFilter,
  modules: readonly ModuleInfo[],
): ScopeItem[] {
  return filterItems(items, { tier: filter.tier, q: filter.q }, modules).filter(
    (item) =>
      (filter.module === "" || item.module_key === filter.module) &&
      (!filter.complexOnly || isComplex(item)),
  );
}

function cents(value: number): number {
  return Math.round(value * 100) / 100;
}

/**
 * The board: releases 1 to one past the highest in use, so there is always an empty release to
 * plan into (at least three, and one past the last built one), then `Not planned`. Cards keep the
 * analyst's module order, so a module's features sit together in every column.
 */
export function boardColumns(
  items: readonly ScopeItem[],
  choices: Choices,
  modules: readonly ModuleInfo[],
  filter: BoardFilter = NO_BOARD_FILTER,
  lockedThrough = 0,
): BoardColumn[] {
  const used = items.map((item) => {
    const choice = choiceOf(choices, item);
    return choice.selected ? choice.release : 0;
  });
  const last = Math.min(
    MAX_RELEASE,
    Math.max(MIN_RELEASE_COLUMNS, lockedThrough + 1, Math.max(0, ...used) + 1),
  );
  const order = new Map(modules.map((info, index) => [info.key, index]));
  const sorted = [...items].sort(
    (a, b) =>
      (order.get(a.module_key) ?? modules.length) - (order.get(b.module_key) ?? modules.length) ||
      a.position - b.position,
  );
  const shown = new Set(filterBoard(sorted, filter, modules).map((item) => item.id));

  const column = (key: ColumnKey, all: ScopeItem[]): BoardColumn => {
    const release = key === NOT_PLANNED ? null : key;
    let tasks = 0;
    let costUsd = 0;
    for (const item of all) {
      const size = effort(item.size);
      tasks += size.tasks;
      costUsd += size.costUsd;
    }
    return {
      key,
      title: release === null ? "Not planned" : releaseLabel(release),
      hint:
        release === null
          ? "Proposed, but built only when moved into a release."
          : release === 1
            ? "What ships first: the core journey."
            : release <= lockedThrough
              ? "Built or being built."
              : "Built after the releases before it.",
      items: all.filter((item) => shown.has(item.id)),
      features: all.length,
      tasks,
      costUsd: cents(costUsd),
      locked: release !== null && release <= lockedThrough,
    };
  };

  const columns: BoardColumn[] = [];
  for (let release = 1; release <= last; release += 1) {
    columns.push(
      column(
        release,
        sorted.filter((item) => {
          const choice = choiceOf(choices, item);
          return choice.selected && choice.release === release;
        }),
      ),
    );
  }
  columns.push(
    column(
      NOT_PLANNED,
      sorted.filter((item) => !choiceOf(choices, item).selected),
    ),
  );
  return columns;
}

export interface MoveRules {
  /** After approval, features are confirmed requirements: they move only between open releases. */
  approved: boolean;
  /** Releases 1..n are built or being built (`built_through`). */
  lockedThrough: number;
}

/** Why a feature cannot move to a column, in words; null when it can. */
export function moveBlocked(
  item: ScopeItem,
  choice: Choice,
  target: ColumnKey,
  rules: MoveRules,
): string | null {
  const from = columnOf(choice);
  if (from === target) return "It is already there";
  if (!rules.approved) return null;
  if (from !== NOT_PLANNED && from <= rules.lockedThrough) {
    return `Release ${String(from)} is built or being built`;
  }
  if (target === NOT_PLANNED) {
    return item.selected
      ? "An approved feature stays in the plan: move it to a later release instead"
      : null;
  }
  if (target <= rules.lockedThrough) return `Release ${String(target)} is built or being built`;
  return null;
}

/** The choice that puts a feature in a column. */
export function movePatch(target: ColumnKey): Partial<Choice> {
  return target === NOT_PLANNED ? { selected: false } : { selected: true, release: target };
}
