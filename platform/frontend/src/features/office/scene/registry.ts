/**
 * Shared, mutable lookup between the 3D scene and the DOM overlay of one office instance.
 * Robots register their scene objects; labels register their DOM elements; one projector inside
 * the canvas moves every label each frame by writing `style.transform`, so labels follow robots
 * without React re-renders.
 */
import type { Object3D } from "three";

export interface Anchor {
  object?: Object3D;
  /** Static world position (rooms, workstations). */
  position?: [number, number, number];
  /** Height above the object origin at which the label sits. */
  lift: number;
  /**
   * Room signs only: spots to try in order; the projector takes the first one no agent's name
   * plate covers, so a sign is never half hidden under a plate.
   */
  candidates?: [number, number, number][];
}

export interface OfficeRegistry {
  anchors: Map<string, Anchor>;
  labels: Map<string, HTMLElement>;
  /** Current world position of each robot, for the locate request and paths. */
  robots: Map<string, Object3D>;
  /** The DOM label layer; the projector sets its label density from the zoom. */
  layers: Map<"labels", HTMLElement>;
}

export type LabelDensity = "detail" | "full" | "medium" | "compact";

/**
 * How much each agent label shows at a zoom (pixels per world unit): zoomed in, the current
 * activity too; at the default desktop framing the name and status badge; tighter, the name alone;
 * only the status icon when the whole office is tiny (phones).
 */
export function labelDensity(zoom: number): LabelDensity {
  if (zoom >= 21) return "detail";
  if (zoom >= 14.5) return "full";
  if (zoom >= 9.5) return "medium";
  return "compact";
}

export function createRegistry(): OfficeRegistry {
  return { anchors: new Map(), labels: new Map(), robots: new Map(), layers: new Map() };
}

export function robotKey(role: string): string {
  return `robot:${role}`;
}

export function deskKey(deskId: string): string {
  return `desk:${deskId}`;
}

export function zoneKey(zoneId: string): string {
  return `zone:${zoneId}`;
}
