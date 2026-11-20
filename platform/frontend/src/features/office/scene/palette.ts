/** Scene colours. Light theme is a daylight office; dark theme is the same office on night shift. */
export interface ScenePalette {
  background: string;
  floor: string;
  floorEdge: string;
  wall: string;
  wallTop: string;
  partition: string;
  glass: string;
  deskTop: string;
  deskBase: string;
  chair: string;
  monitor: string;
  screenOff: string;
  plantPot: string;
  leaves: string;
  rug: string;
  sofa: string;
  rack: string;
  shelf: string;
  bookColors: readonly string[];
  robotBody: string;
  robotJoint: string;
  visor: string;
  /** Selected agent: ring under the robot and the outline of its workstation. */
  selection: string;
  hemiSky: string;
  hemiGround: string;
  hemiIntensity: number;
  sunIntensity: number;
  ambientGlow: number;
  zoneTintStrength: number;
}

export const DAY: ScenePalette = {
  background: "#F5F7FB",
  floor: "#EFE6D8",
  floorEdge: "#D9CCB8",
  wall: "#F7F5F1",
  wallTop: "#DCE3EE",
  partition: "#E4DED4",
  glass: "#9DC2F2",
  deskTop: "#FFFFFF",
  deskBase: "#0D2B52",
  chair: "#3A4A63",
  monitor: "#1E293B",
  screenOff: "#334155",
  plantPot: "#E5E7EB",
  leaves: "#4E9A6B",
  rug: "#DCCDB6",
  sofa: "#33507A",
  rack: "#1F2B3D",
  shelf: "#B08B62",
  bookColors: ["#2563EB", "#0D2B52", "#B45309", "#16A34A", "#DC2626", "#7C3AED"],
  robotBody: "#F8FAFC",
  robotJoint: "#CBD5E1",
  visor: "#0A1E38",
  selection: "#2563EB",
  hemiSky: "#FFFFFF",
  hemiGround: "#D9CBB5",
  hemiIntensity: 1.55,
  sunIntensity: 1.9,
  ambientGlow: 0.6,
  zoneTintStrength: 0.5,
};

export const NIGHT: ScenePalette = {
  background: "#07152A",
  floor: "#4A4238",
  floorEdge: "#3A332B",
  wall: "#273246",
  wallTop: "#1C3457",
  partition: "#3A3F4A",
  glass: "#3B82F6",
  deskTop: "#CBD5E1",
  deskBase: "#0D2B52",
  chair: "#253247",
  monitor: "#0F172A",
  screenOff: "#1E293B",
  plantPot: "#64748B",
  leaves: "#2F6B49",
  rug: "#5A4E40",
  sofa: "#24395A",
  rack: "#111827",
  shelf: "#6B5238",
  bookColors: ["#3B82F6", "#1E3A8A", "#92400E", "#15803D", "#B91C1C", "#6D28D9"],
  robotBody: "#E2E8F0",
  robotJoint: "#94A3B8",
  visor: "#020617",
  selection: "#60A5FA",
  hemiSky: "#9FB7E0",
  hemiGround: "#2A2620",
  hemiIntensity: 0.65,
  sunIntensity: 0.55,
  ambientGlow: 1.4,
  zoneTintStrength: 0.35,
};
