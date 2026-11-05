/** View state of the office (what the user looks at), separate from execution state. */
import { create } from "zustand";

import type { DepartmentId } from "@/features/execution/roles";

export type CameraCommand =
  | { kind: "zoom"; factor: number }
  | { kind: "reset" }
  | { kind: "focus"; role: string }
  | { kind: "rotate"; radians: number };

export interface OfficeUiState {
  selectedRole: string | null;
  department: DepartmentId | "all";
  showActivityLabels: boolean;
  showPaths: boolean;
  showWorkstationLabels: boolean;
  highlightActive: boolean;
  /** Incremented for each command so the camera rig reacts once. */
  command: { id: number; value: CameraCommand } | null;
  select: (role: string | null) => void;
  setDepartment: (department: DepartmentId | "all") => void;
  toggle: (
    key: "showActivityLabels" | "showPaths" | "showWorkstationLabels" | "highlightActive",
  ) => void;
  send: (command: CameraCommand) => void;
  showAll: () => void;
}

const PREFS_KEY = "aifp.office.prefs";

interface Prefs {
  showActivityLabels: boolean;
  showPaths: boolean;
  showWorkstationLabels: boolean;
  highlightActive: boolean;
}

function readPrefs(): Prefs {
  const defaults: Prefs = {
    showActivityLabels: true,
    showPaths: true,
    showWorkstationLabels: false,
    highlightActive: true,
  };
  try {
    const raw = window.localStorage.getItem(PREFS_KEY);
    if (!raw) return defaults;
    const parsed = JSON.parse(raw) as Partial<Prefs>;
    return {
      showActivityLabels: parsed.showActivityLabels ?? defaults.showActivityLabels,
      showPaths: parsed.showPaths ?? defaults.showPaths,
      showWorkstationLabels: parsed.showWorkstationLabels ?? defaults.showWorkstationLabels,
      highlightActive: parsed.highlightActive ?? defaults.highlightActive,
    };
  } catch {
    return defaults;
  }
}

function writePrefs(state: Prefs) {
  try {
    window.localStorage.setItem(PREFS_KEY, JSON.stringify(state));
  } catch {
    // preferences apply for this page view
  }
}

let commandId = 0;

export const useOfficeUi = create<OfficeUiState>((set, get) => ({
  selectedRole: null,
  department: "all",
  ...readPrefs(),
  command: null,
  select: (role) => {
    set({ selectedRole: role });
    if (role) get().send({ kind: "focus", role });
  },
  setDepartment: (department) => {
    set({ department });
  },
  toggle: (key) => {
    set((s) => ({ [key]: !s[key] }));
    const s = get();
    writePrefs({
      showActivityLabels: s.showActivityLabels,
      showPaths: s.showPaths,
      showWorkstationLabels: s.showWorkstationLabels,
      highlightActive: s.highlightActive,
    });
  },
  send: (value) => {
    commandId += 1;
    set({ command: { id: commandId, value } });
  },
  showAll: () => {
    set({ department: "all", selectedRole: null });
    get().send({ kind: "reset" });
  },
}));
