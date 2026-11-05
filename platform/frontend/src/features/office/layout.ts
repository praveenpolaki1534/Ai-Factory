/**
 * Office floor plan (pure data, world units ≈ metres, Y up, floor on XZ).
 *
 *   z = -16 ┌────────┬──────────┬────────┬────────┬────────┐
 *           │Planning│Architect.│ Design │  Docs  │ DevOps │   back row (rooms)
 *   z = -6  ├────────┼──────────┴────────┴────────┼────────┤
 *           │Frontend│   Command center + lounge   │Backend │   open plan
 *   z = 5   ├────────┼──────────┬────────┬────────┼────────┤
 *           │  Data  │ Test lab │ Debug  │ Review │Meeting │   front row (rooms)
 *   z = 16  └────────┴──────────┴────────┴────────┴────────┘
 *        x = -24    -13        -3        6       15       24
 *
 * Robots move between spots along a small corridor graph so they walk through doors, not walls.
 */
import type { DepartmentId } from "@/features/execution/roles";
import { ROLES } from "@/features/execution/roles";

export interface Vec2 {
  x: number;
  z: number;
}

export interface Zone {
  id: DepartmentId | "meeting";
  name: string;
  x0: number;
  z0: number;
  x1: number;
  z1: number;
  /** Floor tint over the warm base floor. */
  tint: string;
  /** Door on the partition facing the open plan; null for open-plan zones. */
  door: Vec2 | null;
  glass: boolean;
}

export const FLOOR = { x0: -24, z0: -16, x1: 24, z1: 16 } as const;

const BACK = -6;
const FRONT = 5;

export const ZONES: readonly Zone[] = [
  {
    id: "planning",
    name: "Planning",
    x0: -24,
    z0: -16,
    x1: -13,
    z1: BACK,
    tint: "#E9EEF6",
    door: { x: -18.5, z: BACK },
    glass: false,
  },
  {
    id: "architecture",
    name: "Architecture room",
    x0: -13,
    z0: -16,
    x1: -3,
    z1: BACK,
    tint: "#E6E9F7",
    door: { x: -8, z: BACK },
    glass: true,
  },
  {
    id: "design",
    name: "Design studio",
    x0: -3,
    z0: -16,
    x1: 6,
    z1: BACK,
    tint: "#F5E9EF",
    door: { x: 1.5, z: BACK },
    glass: false,
  },
  {
    id: "docs",
    name: "Docs library",
    x0: 6,
    z0: -16,
    x1: 15,
    z1: BACK,
    tint: "#F3ECE1",
    door: { x: 10.5, z: BACK },
    glass: false,
  },
  {
    id: "devops",
    name: "DevOps station",
    x0: 15,
    z0: -16,
    x1: 24,
    z1: BACK,
    tint: "#E8ECEF",
    door: { x: 19.5, z: BACK },
    glass: false,
  },
  {
    id: "frontend",
    name: "Frontend",
    x0: -24,
    z0: BACK,
    x1: -13,
    z1: FRONT,
    tint: "#EEEAF7",
    door: null,
    glass: false,
  },
  {
    id: "command",
    name: "Command center",
    x0: -13,
    z0: BACK,
    x1: 13,
    z1: FRONT,
    tint: "#F1EADF",
    door: null,
    glass: false,
  },
  {
    id: "backend",
    name: "Backend",
    x0: 13,
    z0: BACK,
    x1: 24,
    z1: FRONT,
    tint: "#E4F1EE",
    door: null,
    glass: false,
  },
  {
    id: "data",
    name: "Data center",
    x0: -24,
    z0: FRONT,
    x1: -13,
    z1: 16,
    tint: "#E3EEF3",
    door: { x: -18.5, z: FRONT },
    glass: false,
  },
  {
    id: "testing",
    name: "Testing lab",
    x0: -13,
    z0: FRONT,
    x1: -3,
    z1: 16,
    tint: "#E5F2E8",
    door: { x: -8, z: FRONT },
    glass: true,
  },
  {
    id: "debugging",
    name: "Debug bay",
    x0: -3,
    z0: FRONT,
    x1: 6,
    z1: 16,
    tint: "#F6E7E5",
    door: { x: 1.5, z: FRONT },
    glass: false,
  },
  {
    id: "review",
    name: "Review room",
    x0: 6,
    z0: FRONT,
    x1: 15,
    z1: 16,
    tint: "#F4EFDD",
    door: { x: 10.5, z: FRONT },
    glass: false,
  },
  {
    id: "meeting",
    name: "Meeting room",
    x0: 15,
    z0: FRONT,
    x1: 24,
    z1: 16,
    tint: "#E8EAF2",
    door: { x: 19.5, z: FRONT },
    glass: true,
  },
];

export function zoneById(id: Zone["id"]): Zone | undefined {
  return ZONES.find((z) => z.id === id);
}

export function zoneCenter(zone: Zone): Vec2 {
  return { x: (zone.x0 + zone.x1) / 2, z: (zone.z0 + zone.z1) / 2 };
}

// ---------------------------------------------------------------- corridor graph

export interface GraphNode extends Vec2 {
  id: string;
}

const BACK_LANE = -5;
const FRONT_LANE = 4.2;
const LEFT_X = -12.2;
const RIGHT_X = 12.2;

const NODES: GraphNode[] = [];
const EDGES = new Map<string, Set<string>>();

function node(id: string, x: number, z: number): string {
  if (!NODES.some((n) => n.id === id)) NODES.push({ id, x, z });
  return id;
}

function link(a: string, b: string) {
  if (!EDGES.has(a)) EDGES.set(a, new Set());
  if (!EDGES.has(b)) EDGES.set(b, new Set());
  EDGES.get(a)?.add(b);
  EDGES.get(b)?.add(a);
}

function chain(ids: string[]) {
  for (let i = 1; i < ids.length; i++) {
    const a = ids[i - 1];
    const b = ids[i];
    if (a && b) link(a, b);
  }
}

// Lanes run along the open plan just inside each partition, with stops at every door.
const laneXs = [-18.5, LEFT_X, -8, -7, 0, 1.5, 7, 10.5, RIGHT_X, 19.5];
chain(laneXs.map((x) => node(`back:${String(x)}`, x, BACK_LANE)));
chain(laneXs.map((x) => node(`front:${String(x)}`, x, FRONT_LANE)));
// Side connectors between the lanes, with stops for the frontend and backend bays.
chain([
  node(`back:${String(LEFT_X)}`, LEFT_X, BACK_LANE),
  node("left:mid", LEFT_X, -0.5),
  node(`front:${String(LEFT_X)}`, LEFT_X, FRONT_LANE),
]);
chain([
  node(`back:${String(RIGHT_X)}`, RIGHT_X, BACK_LANE),
  node("right:mid", RIGHT_X, -0.5),
  node(`front:${String(RIGHT_X)}`, RIGHT_X, FRONT_LANE),
]);
link(node("bay:frontend", -14, -0.5), "left:mid");
link(node("bay:backend", 14, -0.5), "right:mid");
// The lounge clusters and the command desk sit between the lanes.
link(node("lounge:left", -7, 1.2), "front:-7");
link("lounge:left", "back:-7");
link(node("lounge:right", 7, 1.2), "front:7");
link("lounge:right", "back:7");
link(node("command:desk", 0, -2.2), "back:0");
// Doors: one node on the partition, one just inside the room.
for (const zone of ZONES) {
  if (!zone.door) continue;
  const lane =
    zone.door.z === BACK ? `back:${String(zone.door.x)}` : `front:${String(zone.door.x)}`;
  const inside = zone.door.z === BACK ? zone.door.z - 1.2 : zone.door.z + 1.2;
  const doorId = node(`door:${zone.id}`, zone.door.x, zone.door.z);
  link(doorId, lane);
  link(node(`room:${zone.id}`, zone.door.x, inside), doorId);
}

export const GRAPH_NODES: readonly GraphNode[] = NODES;

function nodeById(id: string): GraphNode | undefined {
  return NODES.find((n) => n.id === id);
}

function dist(a: Vec2, b: Vec2): number {
  return Math.hypot(a.x - b.x, a.z - b.z);
}

/** Shortest node path (Dijkstra over ~40 nodes). */
function shortest(from: string, to: string): string[] {
  const distances = new Map<string, number>([[from, 0]]);
  const previous = new Map<string, string>();
  const open = new Set<string>(NODES.map((n) => n.id));
  while (open.size > 0) {
    let current: string | null = null;
    let best = Infinity;
    for (const id of open) {
      const d = distances.get(id) ?? Infinity;
      if (d < best) {
        best = d;
        current = id;
      }
    }
    if (current === null || best === Infinity) break;
    if (current === to) break;
    open.delete(current);
    const here = nodeById(current);
    for (const next of EDGES.get(current) ?? []) {
      const there = nodeById(next);
      if (!here || !there || !open.has(next)) continue;
      const candidate = best + dist(here, there);
      if (candidate < (distances.get(next) ?? Infinity)) {
        distances.set(next, candidate);
        previous.set(next, current);
      }
    }
  }
  const path: string[] = [];
  let step: string | undefined = to;
  while (step) {
    path.unshift(step);
    if (step === from) break;
    step = previous.get(step);
  }
  return path[0] === from ? path : [from, to];
}

function nearestNode(p: Vec2): GraphNode {
  let best = NODES[0] ?? { id: "origin", x: 0, z: 0 };
  let bestD = Infinity;
  for (const n of NODES) {
    const d = dist(n, p);
    if (d < bestD) {
      bestD = d;
      best = n;
    }
  }
  return best;
}

// ---------------------------------------------------------------- spots

export interface Spot extends Vec2 {
  /** Yaw the robot faces when it stands or sits here (radians, 0 = +z). */
  rot: number;
  /** Graph node the spot is reached from. */
  access: string;
}

export interface Desk {
  id: string;
  role: string | null;
  department: Zone["id"];
  x: number;
  z: number;
  /** Yaw of the seated robot; the monitor faces it. */
  rot: number;
}

const FACE_BACK = Math.PI; // robot looks toward -z
const FACE_LEFT = -Math.PI / 2; // looks toward -x
const FACE_RIGHT = Math.PI / 2; // looks toward +x

/** One assigned workstation per role plus spare desks so departments look staffed. */
export const DESKS: readonly Desk[] = [
  // Planning
  {
    id: "d-req",
    role: "requirements_analyst",
    department: "planning",
    x: -21,
    z: -12,
    rot: FACE_BACK,
  },
  { id: "d-research", role: "research", department: "planning", x: -16, z: -12, rot: FACE_BACK },
  { id: "d-plan-1", role: null, department: "planning", x: -21, z: -9, rot: FACE_BACK },
  { id: "d-plan-2", role: null, department: "planning", x: -16, z: -9, rot: FACE_BACK },
  // Architecture room (whiteboard on the back wall)
  { id: "d-arch", role: "architect", department: "architecture", x: -10.5, z: -11, rot: FACE_BACK },
  // Design studio
  { id: "d-uiux", role: "uiux", department: "design", x: -0.5, z: -11.5, rot: FACE_BACK },
  { id: "d-design-1", role: null, department: "design", x: 3.5, z: -11.5, rot: FACE_BACK },
  // Docs library
  { id: "d-docs", role: "documentation", department: "docs", x: 8.5, z: -10, rot: FACE_BACK },
  { id: "d-docs-1", role: null, department: "docs", x: 12.5, z: -10, rot: FACE_BACK },
  // DevOps station
  { id: "d-devops", role: "devops", department: "devops", x: 17, z: -11, rot: FACE_BACK },
  { id: "d-devops-1", role: null, department: "devops", x: 21.5, z: -11, rot: FACE_BACK },
  // Frontend bay
  { id: "d-fe", role: "frontend_dev", department: "frontend", x: -20.5, z: -3, rot: FACE_LEFT },
  { id: "d-fe-1", role: null, department: "frontend", x: -20.5, z: 0.5, rot: FACE_LEFT },
  { id: "d-fe-2", role: null, department: "frontend", x: -16.5, z: -3, rot: FACE_LEFT },
  { id: "d-fe-3", role: null, department: "frontend", x: -16.5, z: 0.5, rot: FACE_LEFT },
  // Command center
  { id: "d-orch", role: "orchestrator", department: "command", x: 0, z: -3.6, rot: FACE_BACK },
  // Backend bay
  { id: "d-be", role: "backend_dev", department: "backend", x: 20.5, z: -3, rot: FACE_RIGHT },
  { id: "d-int", role: "integrator", department: "backend", x: 20.5, z: 0.5, rot: FACE_RIGHT },
  { id: "d-be-1", role: null, department: "backend", x: 16.5, z: -3, rot: FACE_RIGHT },
  { id: "d-be-2", role: null, department: "backend", x: 16.5, z: 0.5, rot: FACE_RIGHT },
  // Data center (server racks along the left wall)
  { id: "d-db", role: "database", department: "data", x: -17, z: 9.5, rot: FACE_LEFT },
  { id: "d-mig", role: "migration", department: "data", x: -17, z: 13, rot: FACE_LEFT },
  // Testing lab
  { id: "d-test", role: "testing", department: "testing", x: -10.5, z: 10.5, rot: FACE_BACK },
  { id: "d-test-1", role: null, department: "testing", x: -5.5, z: 10.5, rot: FACE_BACK },
  // Debug bay
  { id: "d-debug", role: "debugging", department: "debugging", x: -0.5, z: 10.5, rot: FACE_BACK },
  { id: "d-debug-1", role: null, department: "debugging", x: 3.5, z: 10.5, rot: FACE_BACK },
  // Review room
  { id: "d-review", role: "code_review", department: "review", x: 8.5, z: 10.5, rot: FACE_BACK },
  { id: "d-security", role: "security", department: "review", x: 12.5, z: 10.5, rot: FACE_BACK },
];

function accessFor(department: Zone["id"]): string {
  if (department === "frontend") return "bay:frontend";
  if (department === "backend") return "bay:backend";
  if (department === "command") return "command:desk";
  return `room:${department}`;
}

const SEAT_OFFSET = 0.95;

/** Where the robot sits at a desk: in front of it, facing the monitor. */
export function seatOf(desk: Desk): Spot {
  return {
    x: desk.x - Math.sin(desk.rot) * SEAT_OFFSET,
    z: desk.z - Math.cos(desk.rot) * SEAT_OFFSET,
    rot: desk.rot,
    access: accessFor(desk.department),
  };
}

export function deskOf(role: string): Desk | undefined {
  return DESKS.find((d) => d.role === role);
}

const LOUNGE_RADIUS = 2.4;

/** Standby spots in two lounge clusters, eight robots each. */
function loungeSpot(index: number): Spot {
  const left = index % 2 === 0;
  const slot = Math.floor(index / 2) % 8;
  const center = left ? { x: -7, z: 1.2 } : { x: 7, z: 1.2 };
  const angle = (slot / 8) * Math.PI * 2 + (left ? 0.2 : -0.2);
  const x = center.x + Math.cos(angle) * LOUNGE_RADIUS;
  const z = center.z + Math.sin(angle) * LOUNGE_RADIUS;
  // Face the cluster centre.
  return {
    x,
    z,
    rot: Math.atan2(center.x - x, center.z - z),
    access: left ? "lounge:left" : "lounge:right",
  };
}

const MEETING_CENTER = { x: 19.5, z: 11 };

function meetingSpot(index: number): Spot {
  const angle = (index / 10) * Math.PI * 2;
  const x = MEETING_CENTER.x + Math.cos(angle) * 2.1;
  const z = MEETING_CENTER.z + Math.sin(angle) * 1.5;
  return {
    x,
    z,
    rot: Math.atan2(MEETING_CENTER.x - x, MEETING_CENTER.z - z),
    access: "room:meeting",
  };
}

export const MEETING_TABLE = MEETING_CENTER;

function roleIndex(role: string): number {
  const i = ROLES.findIndex((r) => r.role === role);
  if (i >= 0) return i;
  let hash = 0;
  for (const ch of role) hash = (hash * 31 + ch.charCodeAt(0)) % 997;
  return ROLES.length + (hash % 8);
}

/** Unknown roles get the spare desk of the command center. */
export function spotFor(role: string, placement: "lounge" | "desk" | "meeting"): Spot {
  if (placement === "meeting") return meetingSpot(roleIndex(role) % 10);
  if (placement === "desk") {
    const desk = deskOf(role);
    if (desk) return seatOf(desk);
    return { x: 4 + (roleIndex(role) % 4) * 1.2, z: -2.5, rot: FACE_BACK, access: "command:desk" };
  }
  return loungeSpot(roleIndex(role));
}

/**
 * Waypoints from the current position to a spot: off the current spot to the nearest corridor
 * node, along the corridor graph, then into the target spot.
 */
export function routeTo(from: Vec2, fromAccess: string | null, target: Spot): Vec2[] {
  const start = (fromAccess ? nodeById(fromAccess) : undefined) ?? nearestNode(from);
  const end = nodeById(target.access) ?? nearestNode(target);
  if (dist(from, target) < 2.5 && start.id === end.id) return [{ x: target.x, z: target.z }];
  const ids = shortest(start.id, end.id);
  const points: Vec2[] = [];
  for (const id of ids) {
    const n = nodeById(id);
    if (n) points.push({ x: n.x, z: n.z });
  }
  points.push({ x: target.x, z: target.z });
  return points;
}

export function pathLength(from: Vec2, points: Vec2[]): number {
  let total = 0;
  let prev = from;
  for (const p of points) {
    total += dist(prev, p);
    prev = p;
  }
  return total;
}
