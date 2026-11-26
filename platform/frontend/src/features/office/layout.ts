/**
 * Office floor plan (pure data, world units ≈ metres, Y up, floor on XZ).
 *
 *   z = -16 ┌────────┬──────────┬────────┬────────┬────────┐
 *           │Planning│Architect.│ Design │  Docs  │ DevOps │   back row (rooms)
 *   z = -6  ├────────┼──────────┴────────┴────────┼────────┤
 *           │Frontend│ Command center + lounge hall│Backend │   open plan (the hall: waiting agents)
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

// Lanes run along the open plan just inside each partition, with stops at every door, by each
// hall table (±7) and at the hall's two crossings (±3).
const laneXs = [-18.5, LEFT_X, -8, -7, -3, 0, 1.5, 3, 7, 10.5, RIGHT_X, 19.5];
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
// The hall's seating circles sit between the lanes; robots cross between the lanes beside them
// (x = ±3), never through a table. Each seat is reached from the lane on its side.
chain(["back:-3", node("hall:west", -3, -0.5), "front:-3"]);
chain(["back:3", node("hall:east", 3, -0.5), "front:3"]);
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
// Inside the meeting room, robots walk round the table to the chairs on its far side.
link(node("meeting:west", 16.6, 11), "room:meeting");
link(node("meeting:east", 22.4, 11), "room:meeting");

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
  // The transformation's strategy desks (docs 18 §5), beside the analysts they read from.
  { id: "d-plan-1", role: "strategist", department: "planning", x: -21, z: -9, rot: FACE_BACK },
  { id: "d-plan-2", role: "innovation", department: "planning", x: -16, z: -9, rot: FACE_BACK },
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
  { id: "d-be", role: "backend_dev", department: "backend", x: 16.5, z: -3, rot: FACE_RIGHT },
  { id: "d-int", role: "integrator", department: "backend", x: 20.5, z: 0.5, rot: FACE_RIGHT },
  { id: "d-be-1", role: null, department: "backend", x: 20.5, z: -3, rot: FACE_RIGHT },
  { id: "d-be-2", role: null, department: "backend", x: 16.5, z: 0.5, rot: FACE_RIGHT },
  // Data center (server racks along the left wall)
  { id: "d-db", role: "database", department: "data", x: -17, z: 8.5, rot: FACE_LEFT },
  { id: "d-mig", role: "migration", department: "data", x: -17, z: 13, rot: FACE_LEFT },
  // Testing lab
  { id: "d-test", role: "testing", department: "testing", x: -8, z: 9.5, rot: FACE_BACK },
  { id: "d-test-1", role: null, department: "testing", x: -5, z: 9.5, rot: FACE_BACK },
  // Debug bay
  { id: "d-debug", role: "debugging", department: "debugging", x: -0.5, z: 10.5, rot: FACE_BACK },
  { id: "d-debug-1", role: null, department: "debugging", x: 3.5, z: 10.5, rot: FACE_BACK },
  // Review room
  { id: "d-review", role: "code_review", department: "review", x: 8.5, z: 10.5, rot: FACE_BACK },
  { id: "d-security", role: "security", department: "review", x: 12.5, z: 13.5, rot: FACE_BACK },
  { id: "d-cost", role: "cost_analyst", department: "review", x: 12.5, z: 10.5, rot: FACE_BACK },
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

const MEETING_CENTER = { x: 19.5, z: 11 };

function meetingSpot(index: number): Spot {
  const angle = (index / 10) * Math.PI * 2;
  const x = MEETING_CENTER.x + Math.cos(angle) * 2.1;
  const z = MEETING_CENTER.z + Math.sin(angle) * 1.5;
  // Chairs on the far side of the table are reached round its ends, not across it.
  const farSide = z > MEETING_CENTER.z - 0.01;
  return {
    x,
    z,
    rot: Math.atan2(MEETING_CENTER.x - x, MEETING_CENTER.z - z),
    access: farSide ? (x < MEETING_CENTER.x ? "meeting:west" : "meeting:east") : "room:meeting",
  };
}

/** Every chair around the meeting table, for the scene to draw. */
export const MEETING_SEATS: readonly Spot[] = Array.from({ length: 10 }, (_, i) => meetingSpot(i));

export const MEETING_TABLE = MEETING_CENTER;

function roleIndex(role: string): number {
  const i = ROLES.findIndex((r) => r.role === role);
  if (i >= 0) return i;
  let hash = 0;
  for (const ch of role) hash = (hash * 31 + ch.charCodeAt(0)) % 997;
  return ROLES.length + (hash % 8);
}

/** The two round tables of the hall; agents without a task in hand sit in a circle around them. */
export const HALL_TABLES: readonly Vec2[] = [
  { x: -7, z: 1.2 },
  { x: 7, z: 1.2 },
];
/** Radius of the round table top, and of the circle of stools around it. */
export const HALL_TABLE_RADIUS = 0.95;
const HALL_RADIUS = 2.2;
/** Nine stools a table: eighteen places for the eighteen roles that wait in the hall. */
export const HALL_PER_TABLE = 9;

/** A stool in the circle round one of the hall's tables, facing the table. Roles alternate
 * between the tables so both circles fill evenly; a seat is reached from the lane on its side. */
function hallSpot(index: number): Spot {
  const slot = index % (HALL_TABLES.length * HALL_PER_TABLE);
  const tableIndex = slot % HALL_TABLES.length;
  const table = HALL_TABLES[tableIndex] ?? { x: 0, z: 0 };
  const k = Math.floor(slot / HALL_TABLES.length);
  // Half a step off the axes, so no stool blocks the straight walk in from either lane.
  const angle = ((k + 0.5) / HALL_PER_TABLE) * Math.PI * 2;
  const x = table.x + Math.cos(angle) * HALL_RADIUS;
  const z = table.z + Math.sin(angle) * HALL_RADIUS;
  return {
    x,
    z,
    rot: Math.atan2(table.x - x, table.z - z),
    access: `${z < table.z ? "back" : "front"}:${String(table.x)}`,
  };
}

/** Which hall table a role sits at and its place round it (0-8), so a table's conversation can
 * pass from seat to seat; null for the orchestrator, which waits at its own desk. */
export function hallSeat(role: string): { table: number; place: number } | null {
  if (role === "orchestrator") return null;
  const slot = roleIndex(role) % (HALL_TABLES.length * HALL_PER_TABLE);
  return { table: slot % HALL_TABLES.length, place: Math.floor(slot / HALL_TABLES.length) };
}

/** Every stool of the hall's circles, for the scene to draw. */
export const HALL_SEATS: readonly Spot[] = Array.from(
  { length: HALL_TABLES.length * HALL_PER_TABLE },
  (_, i) => hallSpot(i),
);

/**
 * Where a robot stands: its own workstation while it works, a chair in the meeting room during
 * an exchange, or a place in the hall while it waits for work.
 */
export type Station = "desk" | "hall" | "meeting";

/** The orchestrator's desk is in the hall itself, so it never leaves it to wait. Unknown roles get
 * a spare seat by the command center desk. */
export function spotFor(role: string, station: Station): Spot {
  if (station === "meeting") return meetingSpot(roleIndex(role) % 10);
  if (station === "hall" && role !== "orchestrator") return hallSpot(roleIndex(role));
  const desk = deskOf(role);
  if (desk) return seatOf(desk);
  return { x: 4 + (roleIndex(role) % 4) * 1.2, z: -2.5, rot: FACE_BACK, access: "command:desk" };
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
