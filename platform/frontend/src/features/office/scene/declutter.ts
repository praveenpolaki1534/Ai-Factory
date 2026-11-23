/** Keeping the office's floating labels apart (pure; used by the label projector). */
export interface Rect {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export function overlap(a: Rect, b: Rect): number {
  const w = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0);
  const h = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0);
  return w > 0 && h > 0 ? w * h : 0;
}

export interface Plate {
  element?: HTMLElement;
  x: number;
  y: number;
  w: number;
  h: number;
  /** Desk name plates hang below their anchor; agent plates rise above it. */
  below: boolean;
  top: boolean;
}

const GAP = 2;
const MAX_NUDGES = 12;

export function plateRect(plate: Plate, y: number): Rect {
  return plate.below
    ? { x0: plate.x - plate.w / 2, y0: y, x1: plate.x + plate.w / 2, y1: y + plate.h }
    : { x0: plate.x - plate.w / 2, y0: y - plate.h, x1: plate.x + plate.w / 2, y1: y };
}

/**
 * Keeps plates from covering each other (pure, exported for tests). The selected agent's plate and
 * then the nearest ones (lowest on screen) keep their spot; a plate that would overlap one already
 * placed moves just clear of it, up for agent plates and down for desk plates. Returns the final y
 * of every plate, in input order.
 */
export function declutter(plates: readonly Plate[]): number[] {
  const order = plates
    .map((plate, index) => ({ plate, index }))
    .sort((a, b) => Number(b.plate.top) - Number(a.plate.top) || b.plate.y - a.plate.y);
  const placed: Rect[] = [];
  const ys = plates.map((plate) => plate.y);
  for (const { plate, index } of order) {
    let y = plate.y;
    for (let i = 0; i < MAX_NUDGES; i++) {
      const rect = plateRect(plate, y);
      const hit = placed.find((other) => overlap(rect, other) > 1);
      if (!hit) break;
      y = plate.below ? hit.y1 + GAP : hit.y0 - GAP;
    }
    ys[index] = y;
    placed.push(plateRect(plate, y));
  }
  return ys;
}
