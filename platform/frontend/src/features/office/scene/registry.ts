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
}

export interface OfficeRegistry {
  anchors: Map<string, Anchor>;
  labels: Map<string, HTMLElement>;
  /** Current world position of each robot, for camera focus and paths. */
  robots: Map<string, Object3D>;
}

export function createRegistry(): OfficeRegistry {
  return { anchors: new Map(), labels: new Map(), robots: new Map() };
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
