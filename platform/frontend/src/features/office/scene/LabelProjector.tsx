import { useFrame } from "@react-three/fiber";
import { Vector3 } from "three";

import { labelDensity, type OfficeRegistry } from "@/features/office/scene/registry";

const point = new Vector3();

/** Moves every DOM label to its anchor's screen position and depth order, once per rendered frame. */
export function LabelProjector({ registry }: { registry: OfficeRegistry }) {
  useFrame(({ camera, size }) => {
    const layer = registry.layers.get("labels");
    if (layer) {
      const density = labelDensity(camera.zoom);
      if (layer.dataset.density !== density) layer.dataset.density = density;
    }
    for (const [key, element] of registry.labels) {
      const anchor = registry.anchors.get(key);
      if (!anchor) {
        element.style.visibility = "hidden";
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
      element.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0)`;
      // Nearer labels (lower on screen) draw over farther ones; the selected agent over all;
      // room signs stay underneath agents.
      const z =
        element.dataset.layer === "room"
          ? 1
          : 1000 + Math.round(y) + (element.dataset.top === "true" ? 100_000 : 0);
      element.style.zIndex = String(z);
      element.style.visibility = visible ? "visible" : "hidden";
    }
  });
  return null;
}
