import { useLayoutEffect, useMemo, useRef } from "react";
import {
  type BufferGeometry,
  Color,
  type InstancedMesh,
  type Material,
  Matrix4,
  Quaternion,
  Euler,
  Vector3,
} from "three";

export interface InstanceItem {
  position: [number, number, number];
  rotation?: [number, number, number];
  scale?: [number, number, number];
  color?: string;
}

interface Props {
  geometry: BufferGeometry;
  material: Material;
  items: readonly InstanceItem[];
  castShadow?: boolean;
  receiveShadow?: boolean;
}

const matrix = new Matrix4();
const quaternion = new Quaternion();
const euler = new Euler();
const position = new Vector3();
const scale = new Vector3();
const color = new Color();

/** One draw call for many copies of the same furniture piece (performance requirement). */
export function Instances({
  geometry,
  material,
  items,
  castShadow = false,
  receiveShadow = true,
}: Props) {
  const ref = useRef<InstancedMesh>(null);
  const hasColors = useMemo(() => items.some((i) => i.color), [items]);
  useLayoutEffect(() => {
    const mesh = ref.current;
    if (!mesh) return;
    items.forEach((item, i) => {
      position.set(...item.position);
      euler.set(...(item.rotation ?? [0, 0, 0]));
      quaternion.setFromEuler(euler);
      scale.set(...(item.scale ?? [1, 1, 1]));
      matrix.compose(position, quaternion, scale);
      mesh.setMatrixAt(i, matrix);
      if (hasColors) mesh.setColorAt(i, color.set(item.color ?? "#ffffff"));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    mesh.computeBoundingSphere();
  }, [items, hasColors]);
  return (
    <instancedMesh
      ref={ref}
      args={[geometry, material, items.length]}
      castShadow={castShadow}
      receiveShadow={receiveShadow}
      frustumCulled={false}
    />
  );
}
