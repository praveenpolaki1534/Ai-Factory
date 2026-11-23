import { useFrame } from "@react-three/fiber";
import type { Camera } from "three";
import { Vector3 } from "three";

import {
  declutter,
  overlap,
  type Plate,
  plateRect,
  type Rect,
} from "@/features/office/scene/declutter";
import { labelDensity, type OfficeRegistry } from "@/features/office/scene/registry";

const point = new Vector3();

function project(
  position: [number, number, number],
  camera: Camera,
  size: { width: number; height: number },
) {
  point.set(position[0], position[1], position[2]);
  point.project(camera);
  return {
    x: (point.x * 0.5 + 0.5) * size.width,
    y: (-point.y * 0.5 + 0.5) * size.height,
    z: point.z,
  };
}

/**
 * Moves every DOM label to its anchor's screen position and depth order, once per rendered frame.
 * Agent plates go first and are nudged apart so none covers another; each room sign then takes
 * the first of its spots that no plate covers.
 */
export function LabelProjector({ registry }: { registry: OfficeRegistry }) {
  useFrame(({ camera, size }) => {
    const layer = registry.layers.get("labels");
    if (layer) {
      const density = labelDensity(camera.zoom);
      if (layer.dataset.density !== density) layer.dataset.density = density;
    }
    const plates: Rect[] = [];
    const pending: (Plate & { element: HTMLElement })[] = [];
    const signs: [HTMLElement, [number, number, number][]][] = [];
    for (const [key, element] of registry.labels) {
      const anchor = registry.anchors.get(key);
      if (!anchor) {
        element.style.visibility = "hidden";
        continue;
      }
      if (anchor.candidates?.length) {
        signs.push([element, anchor.candidates]);
        continue;
      }
      if (anchor.object) anchor.object.getWorldPosition(point);
      else if (anchor.position)
        point.set(anchor.position[0], anchor.position[1], anchor.position[2]);
      else continue;
      point.y += anchor.lift;
      point.project(camera);
      const x = (point.x * 0.5 + 0.5) * size.width;
      const y = (-point.y * 0.5 + 0.5) * size.height;
      const visible =
        point.z < 1 && x > -80 && x < size.width + 80 && y > -40 && y < size.height + 80;
      // Nearer labels (lower on screen) draw over farther ones; the selected agent over all;
      // room signs stay underneath agents.
      const room = element.dataset.layer === "room";
      const z = room ? 1 : 1000 + Math.round(y) + (element.dataset.top === "true" ? 100_000 : 0);
      element.style.zIndex = String(z);
      element.style.visibility = visible ? "visible" : "hidden";
      if (visible && !room) {
        pending.push({
          element,
          x,
          y,
          w: element.offsetWidth,
          h: element.offsetHeight,
          below: element.dataset.hang === "below",
          top: element.dataset.top === "true",
        });
      } else {
        element.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0)`;
      }
    }
    // Agent plates hang centred above their anchor, desk plates below it (see OfficeLabels).
    const ys = declutter(pending);
    pending.forEach((plate, i) => {
      const y = ys[i] ?? plate.y;
      plate.element.style.transform = `translate3d(${plate.x.toFixed(1)}px, ${y.toFixed(1)}px, 0)`;
      plates.push(plateRect(plate, y));
    });
    for (const [element, candidates] of signs) {
      const w = element.offsetWidth;
      const h = element.offsetHeight;
      let best: { x: number; y: number; z: number } | null = null;
      let bestCover = Infinity;
      for (const candidate of candidates) {
        const p = project(candidate, camera, size);
        // Signs hang centred below their anchor.
        const rect = { x0: p.x - w / 2, y0: p.y, x1: p.x + w / 2, y1: p.y + h };
        let cover = 0;
        for (const plate of plates) cover += overlap(rect, plate);
        if (cover < bestCover) {
          best = p;
          bestCover = cover;
        }
        if (cover === 0) break;
      }
      if (!best) continue;
      element.style.transform = `translate3d(${best.x.toFixed(1)}px, ${best.y.toFixed(1)}px, 0)`;
      element.style.zIndex = "1";
      // A sign every spot of which sits under a plate stays hidden rather than show cut off.
      const visible =
        best.z < 1 &&
        best.x > -80 &&
        best.x < size.width + 80 &&
        best.y > -40 &&
        best.y < size.height + 80 &&
        bestCover <= w * h * 0.15;
      element.style.visibility = visible ? "visible" : "hidden";
    }
  });
  return null;
}
