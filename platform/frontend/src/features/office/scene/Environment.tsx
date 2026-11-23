import { useFrame } from "@react-three/fiber";
import { useEffect, useMemo } from "react";
import {
  BoxGeometry,
  CylinderGeometry,
  IcosahedronGeometry,
  MeshBasicMaterial,
  MeshStandardMaterial,
  PlaneGeometry,
} from "three";

import {
  DESKS,
  FLOOR,
  HALL_SEATS,
  HALL_TABLE_RADIUS,
  HALL_TABLES,
  MEETING_SEATS,
  MEETING_TABLE,
  seatOf,
  ZONES,
  type Zone,
} from "@/features/office/layout";
import { Instances, type InstanceItem } from "@/features/office/scene/Instances";
import type { ScenePalette } from "@/features/office/scene/palette";

const WALL_H = 2.6;
const PART_H = 0.95;
const GLASS_H = 2.2;
const T = 0.14; // wall thickness
const DOOR = 2.4;

interface Segment {
  x: number;
  z: number;
  w: number;
  d: number;
  h: number;
}

/** Split a partition line by door gaps. */
function segmentsAlongX(z: number, x0: number, x1: number, doors: number[], h: number): Segment[] {
  const cuts = doors.filter((d) => d > x0 && d < x1).sort((a, b) => a - b);
  const out: Segment[] = [];
  let start = x0;
  for (const door of cuts) {
    const end = door - DOOR / 2;
    if (end > start) out.push({ x: (start + end) / 2, z, w: end - start, d: T, h });
    start = door + DOOR / 2;
  }
  if (x1 > start) out.push({ x: (start + x1) / 2, z, w: x1 - start, d: T, h });
  return out;
}

function forward(rot: number): [number, number] {
  return [Math.sin(rot), Math.cos(rot)];
}

function useDisposeAll(items: readonly { dispose: () => void }[]) {
  useEffect(
    () => () => {
      for (const item of items) item.dispose();
    },
    [items],
  );
}

interface Props {
  palette: ScenePalette;
  /** Run status colour shown on the command center screen wall. */
  runColor: string;
  /** Departments with an active agent (racks blink, screens glow). */
  activeDepartments: ReadonlySet<string>;
  dimmedZones: ReadonlySet<string>;
}

export function Environment({ palette, runColor, activeDepartments, dimmedZones }: Props) {
  const geometries = useMemo(
    () =>
      [
        new BoxGeometry(1, 1, 1),
        new CylinderGeometry(1, 1, 1, 24),
        new PlaneGeometry(1, 1),
        new IcosahedronGeometry(1, 0),
      ] as const,
    [],
  );
  useDisposeAll(geometries);
  const [box, cylinder, plane, ico] = geometries;

  const mats = useMemo(
    () =>
      [
        new MeshStandardMaterial({ color: palette.floor, roughness: 0.92 }),
        new MeshStandardMaterial({ color: palette.wall, roughness: 0.85 }),
        new MeshStandardMaterial({ color: palette.partition, roughness: 0.8 }),
        new MeshStandardMaterial({
          color: palette.glass,
          transparent: true,
          opacity: 0.16,
          roughness: 0.1,
          metalness: 0.1,
          depthWrite: false,
        }),
        new MeshStandardMaterial({ color: palette.deskTop, roughness: 0.45 }),
        new MeshStandardMaterial({ color: palette.deskBase, roughness: 0.55, metalness: 0.15 }),
        new MeshStandardMaterial({ color: palette.chair, roughness: 0.7 }),
        new MeshStandardMaterial({ color: palette.monitor, roughness: 0.4, metalness: 0.3 }),
        new MeshStandardMaterial({ color: palette.plantPot, roughness: 0.6 }),
        new MeshStandardMaterial({ color: palette.leaves, roughness: 0.8, flatShading: true }),
        new MeshStandardMaterial({ color: palette.rug, roughness: 1 }),
        new MeshStandardMaterial({ color: palette.sofa, roughness: 0.85 }),
        new MeshStandardMaterial({ color: palette.rack, roughness: 0.4, metalness: 0.4 }),
        new MeshStandardMaterial({ color: palette.shelf, roughness: 0.75 }),
        new MeshStandardMaterial({ color: "#ffffff", roughness: 0.7 }),
        new MeshStandardMaterial({ color: palette.floorEdge, roughness: 0.9 }),
        new MeshStandardMaterial({ color: palette.wallTop, roughness: 0.6 }),
        new MeshBasicMaterial({ color: "#22c55e", toneMapped: false }),
      ] as const,
    [palette],
  );
  useDisposeAll(mats);
  const [
    floorM,
    wallM,
    partM,
    glassM,
    deskTopM,
    deskBaseM,
    chairM,
    monitorM,
    potM,
    leavesM,
    rugM,
    sofaM,
    rackM,
    shelfM,
    tintedM,
    edgeM,
    wallTopM,
    rackLightM,
  ] = mats;

  const layout = useMemo(() => buildLayout(palette), [palette]);

  // Server rack lights pulse while a data-department agent works; static otherwise.
  const dataActive = activeDepartments.has("data");
  useFrame(({ clock }) => {
    const t = clock.getElapsedTime();
    const pulse = dataActive ? 0.55 + 0.45 * Math.abs(Math.sin(t * 3.1)) : 0.35;
    rackLightM.color.setRGB(0.15 * pulse, 0.85 * pulse, 0.55 * pulse);
  });

  return (
    <group>
      {/* Floor slab with an edge so the cutaway reads as a model. */}
      <mesh
        geometry={box}
        material={floorM}
        position={[0, -0.1, 0]}
        scale={[FLOOR.x1 - FLOOR.x0, 0.2, FLOOR.z1 - FLOOR.z0]}
        receiveShadow
      />
      <mesh
        geometry={box}
        material={edgeM}
        position={[0, -0.6, 0]}
        scale={[FLOOR.x1 - FLOOR.x0 + 0.02, 0.8, FLOOR.z1 - FLOOR.z0 + 0.02]}
      />

      {/* Department floor tints. */}
      {ZONES.map((zone) => (
        <ZoneTile
          key={zone.id}
          zone={zone}
          geometry={plane}
          dimmed={dimmedZones.has(zone.id)}
          strength={palette.zoneTintStrength}
        />
      ))}

      {/* Outer walls on the far sides (cutaway towards the camera). */}
      <mesh
        geometry={box}
        material={wallM}
        position={[0, WALL_H / 2, FLOOR.z0 + T / 2]}
        scale={[FLOOR.x1 - FLOOR.x0, WALL_H, T]}
        castShadow
        receiveShadow
      />
      <mesh
        geometry={box}
        material={wallM}
        position={[FLOOR.x0 + T / 2, WALL_H / 2, 0]}
        scale={[T, WALL_H, FLOOR.z1 - FLOOR.z0]}
        castShadow
        receiveShadow
      />
      <mesh
        geometry={box}
        material={wallTopM}
        position={[0, WALL_H + 0.03, FLOOR.z0 + T / 2]}
        scale={[FLOOR.x1 - FLOOR.x0, 0.06, T + 0.02]}
      />
      <mesh
        geometry={box}
        material={wallTopM}
        position={[FLOOR.x0 + T / 2, WALL_H + 0.03, 0]}
        scale={[T + 0.02, 0.06, FLOOR.z1 - FLOOR.z0]}
      />

      {/* Partitions and glass. */}
      <Instances geometry={box} material={partM} items={layout.partitions} castShadow />
      <Instances geometry={box} material={glassM} items={layout.glass} receiveShadow={false} />

      {/* Workstations: navy base, white top, chair, keyboard. Monitors live in <Workstations>. */}
      <Instances geometry={box} material={deskTopM} items={layout.deskTops} castShadow />
      <Instances geometry={box} material={deskBaseM} items={layout.deskBases} castShadow />
      <Instances geometry={box} material={chairM} items={layout.chairs} castShadow />
      <Instances geometry={box} material={monitorM} items={layout.keyboards} />

      {/* Lounge, plants, rugs, meeting table. */}
      <Instances geometry={cylinder} material={rugM} items={layout.rugs} />
      <Instances geometry={cylinder} material={sofaM} items={layout.stools} castShadow />
      <Instances geometry={cylinder} material={deskBaseM} items={layout.stoolStems} />
      <Instances geometry={cylinder} material={deskTopM} items={layout.tables} castShadow />
      <Instances geometry={cylinder} material={potM} items={layout.pots} castShadow />
      <Instances geometry={ico} material={leavesM} items={layout.leaves} castShadow />

      {/* Department fixtures. */}
      <Instances geometry={box} material={rackM} items={layout.racks} castShadow />
      <Instances
        geometry={box}
        material={rackLightM}
        items={layout.rackLights}
        receiveShadow={false}
      />
      <Instances geometry={box} material={shelfM} items={layout.shelves} castShadow />
      <Instances geometry={box} material={tintedM} items={layout.books} />
      <Instances geometry={box} material={tintedM} items={layout.boards} />
      <Instances geometry={box} material={deskBaseM} items={layout.benches} castShadow />

      {/* Command center screen wall: shows the run status colour. */}
      <mesh
        geometry={box}
        material={monitorM}
        position={[0, 1.55, -5.55]}
        scale={[6.4, 2.1, 0.12]}
        castShadow
      />
      <mesh geometry={plane} position={[0, 1.55, -5.48]} scale={[6.1, 1.85, 1]}>
        <meshBasicMaterial color={runColor} toneMapped={false} transparent opacity={0.85} />
      </mesh>
    </group>
  );
}

function ZoneTile({
  zone,
  geometry,
  dimmed,
  strength,
}: {
  zone: Zone;
  geometry: PlaneGeometry;
  dimmed: boolean;
  strength: number;
}) {
  return (
    <mesh
      geometry={geometry}
      position={[(zone.x0 + zone.x1) / 2, 0.006, (zone.z0 + zone.z1) / 2]}
      rotation={[-Math.PI / 2, 0, 0]}
      scale={[zone.x1 - zone.x0 - 0.2, zone.z1 - zone.z0 - 0.2, 1]}
      receiveShadow
    >
      <meshStandardMaterial
        color={zone.tint}
        roughness={0.95}
        transparent
        opacity={(dimmed ? 0.15 : 0.75) * strength}
        depthWrite={false}
      />
    </mesh>
  );
}

// ---------------------------------------------------------------- static layout → instance lists

interface Layout {
  partitions: InstanceItem[];
  glass: InstanceItem[];
  deskTops: InstanceItem[];
  deskBases: InstanceItem[];
  chairs: InstanceItem[];
  keyboards: InstanceItem[];
  rugs: InstanceItem[];
  stools: InstanceItem[];
  stoolStems: InstanceItem[];
  tables: InstanceItem[];
  pots: InstanceItem[];
  leaves: InstanceItem[];
  racks: InstanceItem[];
  rackLights: InstanceItem[];
  shelves: InstanceItem[];
  books: InstanceItem[];
  boards: InstanceItem[];
  benches: InstanceItem[];
}

function buildLayout(palette: ScenePalette): Layout {
  const L: Layout = {
    partitions: [],
    glass: [],
    deskTops: [],
    deskBases: [],
    chairs: [],
    keyboards: [],
    rugs: [],
    stools: [],
    stoolStems: [],
    tables: [],
    pots: [],
    leaves: [],
    racks: [],
    rackLights: [],
    shelves: [],
    books: [],
    boards: [],
    benches: [],
  };
  const backDoors = ZONES.filter((z) => z.door?.z === -6).map((z) => z.door?.x ?? 0);
  const frontDoors = ZONES.filter((z) => z.door?.z === 5).map((z) => z.door?.x ?? 0);
  const glassBack = ZONES.filter((z) => z.glass && z.z1 === -6);
  const glassFront = ZONES.filter((z) => z.glass && z.z0 === 5);

  const addSegments = (segments: Segment[], glassZones: Zone[], axis: "x" | "z") => {
    for (const s of segments) {
      L.partitions.push({ position: [s.x, s.h / 2, s.z], scale: [s.w, s.h, s.d] });
      const inGlass = glassZones.some((z) =>
        axis === "x" ? s.x > z.x0 && s.x < z.x1 : s.z > z.z0 && s.z < z.z1,
      );
      if (inGlass) {
        L.glass.push({
          position: [s.x, PART_H + (GLASS_H - PART_H) / 2, s.z],
          scale: [Math.max(s.w, 0.05), GLASS_H - PART_H, Math.max(s.d, 0.05)],
        });
      }
    }
  };
  // Long partitions between rows, with doors.
  addSegments(segmentsAlongX(-6, -24, 24, backDoors, PART_H), glassBack, "x");
  addSegments(segmentsAlongX(5, -24, 24, frontDoors, PART_H), glassFront, "x");
  // Dividers between rooms (no doors), back row and front row.
  for (const x of [-13, -3, 6, 15]) {
    L.partitions.push({ position: [x, PART_H / 2, -11], scale: [T, PART_H, 10] });
    L.partitions.push({ position: [x, PART_H / 2, 10.5], scale: [T, PART_H, 11] });
  }
  for (const zone of ZONES.filter((z) => z.glass)) {
    for (const x of [zone.x0, zone.x1]) {
      if (x <= -24 || x >= 24) continue;
      const zc = (zone.z0 + zone.z1) / 2;
      L.glass.push({
        position: [x, PART_H + (GLASS_H - PART_H) / 2, zc],
        scale: [0.05, GLASS_H - PART_H, zone.z1 - zone.z0],
      });
    }
  }

  for (const desk of DESKS) {
    const [fx, fz] = forward(desk.rot);
    const rot: [number, number, number] = [0, desk.rot, 0];
    const big = desk.role === "orchestrator";
    L.deskTops.push({
      position: [desk.x, 0.75, desk.z],
      rotation: rot,
      scale: [big ? 2.6 : 1.7, 0.06, 0.85],
    });
    L.deskBases.push({
      position: [desk.x + fx * 0.05 - fz * 0.5, 0.37, desk.z + fz * 0.05 + fx * 0.5],
      rotation: rot,
      scale: [0.5, 0.72, 0.72],
    });
    L.deskBases.push({
      position: [desk.x + fx * 0.36, 0.4, desk.z + fz * 0.36],
      rotation: rot,
      scale: [big ? 2.4 : 1.55, 0.62, 0.05],
    });
    const seat = seatOf(desk);
    L.chairs.push({ position: [seat.x, 0.46, seat.z], rotation: rot, scale: [0.52, 0.08, 0.5] });
    L.chairs.push({
      position: [seat.x - fx * 0.27, 0.78, seat.z - fz * 0.27],
      rotation: rot,
      scale: [0.5, 0.56, 0.07],
    });
    L.chairs.push({ position: [seat.x, 0.22, seat.z], rotation: rot, scale: [0.08, 0.44, 0.08] });
    L.keyboards.push({
      position: [desk.x - fx * 0.14, 0.79, desk.z - fz * 0.14],
      rotation: rot,
      scale: [0.55, 0.025, 0.18],
    });
  }

  // The hall: a round table on a round rug in each lounge, ringed by stools where agents without
  // a task in hand sit together.
  for (const t of HALL_TABLES) {
    L.rugs.push({ position: [t.x, 0.015, t.z], scale: [3.0, 0.02, 3.0] });
    L.tables.push({
      position: [t.x, 0.3, t.z],
      scale: [HALL_TABLE_RADIUS, 0.6, HALL_TABLE_RADIUS],
    });
  }
  // Meeting room table, with a stool at every place round it.
  L.tables.push({ position: [MEETING_TABLE.x, 0.38, MEETING_TABLE.z], scale: [1.6, 0.76, 1.05] });
  for (const seat of [...HALL_SEATS, ...MEETING_SEATS]) {
    L.stools.push({ position: [seat.x, 0.42, seat.z], scale: [0.27, 0.1, 0.27] });
    L.stoolStems.push({ position: [seat.x, 0.19, seat.z], scale: [0.06, 0.38, 0.06] });
  }

  // Plants in room corners and along the lounge.
  const plants: [number, number, number][] = [
    [-23.2, -15.2, 1],
    [-13.8, -15.2, 0.8],
    [-3.8, -15.2, 0.9],
    [5.2, -15.2, 0.8],
    [14.2, -15.2, 0.9],
    [23.2, -15.2, 1],
    [-23.2, -5.2, 0.9],
    [-12.8, 4.2, 0.8],
    [12.8, 4.2, 0.8],
    [23.2, -5.2, 0.9],
    [-3.6, -5.2, 0.7],
    [3.6, -5.2, 0.7],
    [-23.2, 15.2, 0.9],
    [23.2, 15.2, 1],
    [14.2, 15.2, 0.8],
    [-12.6, 15.2, 0.8],
  ];
  for (const [x, z, s] of plants) {
    L.pots.push({ position: [x, 0.28 * s, z], scale: [0.32 * s, 0.56 * s, 0.32 * s] });
    L.leaves.push({
      position: [x, 0.85 * s, z],
      scale: [0.55 * s, 0.6 * s, 0.55 * s],
      rotation: [0.3, x, 0.2],
    });
  }

  // Data center racks along the left wall, with status lights.
  for (let i = 0; i < 5; i++) {
    const z = 6.8 + i * 1.75;
    L.racks.push({ position: [-23.1, 1.05, z], scale: [1.0, 2.1, 1.3] });
    for (let j = 0; j < 4; j++) {
      L.rackLights.push({
        position: [-22.58, 0.55 + j * 0.42, z - 0.35 + (j % 2) * 0.25],
        scale: [0.02, 0.06, 0.16],
      });
    }
  }
  // DevOps cabinet.
  L.racks.push({ position: [23.1, 1.0, -12], scale: [1.0, 2.0, 1.6] });

  // Docs library shelves along the back wall with books.
  for (let i = 0; i < 4; i++) {
    const x = 7.3 + i * 2.05;
    L.shelves.push({ position: [x, 1.1, -15.4], scale: [1.9, 2.2, 0.55] });
    for (let row = 0; row < 3; row++) {
      for (let b = 0; b < 6; b++) {
        L.books.push({
          position: [x - 0.75 + b * 0.3, 0.55 + row * 0.62, -15.1],
          scale: [0.2, 0.42 + ((b + row) % 3) * 0.04, 0.05],
          color: palette.bookColors[(b + row + i) % palette.bookColors.length] ?? "#2563EB",
        });
      }
    }
  }
  // Architecture whiteboard, design mood board, review screen.
  L.boards.push({ position: [-8, 1.5, -15.86], scale: [5.2, 1.7, 0.04], color: "#FFFFFF" });
  for (const [x, y, c] of [
    [-9.6, 1.85, "#93C5FD"],
    [-8, 1.85, "#A5B4FC"],
    [-6.4, 1.85, "#93C5FD"],
    [-8.8, 1.2, "#FDE68A"],
    [-7.2, 1.2, "#A7F3D0"],
  ] as const) {
    L.boards.push({ position: [x, y, -15.82], scale: [1.1, 0.42, 0.03], color: c });
  }
  for (const [i, c] of [
    "#F9A8D4",
    "#C4B5FD",
    "#FDE68A",
    "#93C5FD",
    "#86EFAC",
    "#FCA5A5",
  ].entries()) {
    L.boards.push({
      position: [-1.9 + (i % 3) * 1.35, 1.9 - Math.floor(i / 3) * 0.95, -15.86],
      scale: [1.15, 0.8, 0.03],
      color: c,
    });
  }
  // Testing lab benches with test rigs.
  L.benches.push({ position: [-8, 0.45, 14.9], scale: [8, 0.9, 1.0] });
  L.benches.push({ position: [1.5, 0.45, 14.9], scale: [7, 0.9, 1.0] });
  return L;
}
