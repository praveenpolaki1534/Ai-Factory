import {
  Box,
  Map as MapIcon,
  Maximize2,
  Minimize2,
  RotateCcw,
  RotateCw,
  Scan,
  Tags,
  Waypoints,
  ZoomIn,
  ZoomOut,
  Sparkles,
  Armchair,
} from "lucide-react";
import { lazy, type ReactNode, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useShallow } from "zustand/react/shallow";

import { ErrorBoundary } from "@/components/ErrorBoundary";
import { Select } from "@/components/ui/field";
import { DEPARTMENTS, type DepartmentId } from "@/features/execution/roles";
import { useExecution } from "@/features/execution/store";
import { OfficeLabels } from "@/features/office/OfficeLabels";
import { OfficeMap2D } from "@/features/office/OfficeMap2D";
import { useOfficeUi } from "@/features/office/office-ui";
import { isActiveState } from "@/features/office/robot-state";
import type { RolePair } from "@/features/office/scene/CollaborationPaths";
import { createRegistry } from "@/features/office/scene/registry";
import { canUseWebGL } from "@/features/office/webgl";
import { usePrefersReducedMotion, useResolvedTheme } from "@/lib/media";
import { cn } from "@/lib/utils";

const OfficeCanvas = lazy(() => import("@/features/office/scene/OfficeCanvas"));

const VIEW_KEY = "aifp.office.view";

function readView(): "3d" | "map" {
  try {
    return window.localStorage.getItem(VIEW_KEY) === "map" ? "map" : "3d";
  } catch {
    return "3d";
  }
}

interface Props {
  pairs: RolePair[];
  /** Overlays inside the stage (empty states, notices). */
  children?: ReactNode;
  className?: string;
}

/** The interactive office: toolbar, 3D scene (or 2D map) and DOM labels. */
export function OfficeStage({ pairs, children, className }: Props) {
  const [registry] = useState(createRegistry);
  const container = useRef<HTMLDivElement>(null);
  const webgl = useMemo(() => canUseWebGL(), []);
  const [view, setView] = useState<"3d" | "map">(readView);
  const mode = webgl && view === "3d" ? "3d" : "map";
  const reducedMotion = usePrefersReducedMotion();
  const theme = useResolvedTheme();
  const select = useOfficeUi((s) => s.select);
  const selectedRole = useOfficeUi((s) => s.selectedRole);
  const fullscreen = useFullscreen(container);

  const onSelect = (role: string) => {
    select(selectedRole === role ? null : role);
  };

  return (
    <div
      ref={container}
      className={cn(
        "relative flex min-h-0 flex-col overflow-hidden bg-background",
        fullscreen.active && "h-dvh",
        className,
      )}
    >
      <OfficeToolbar
        mode={mode}
        webgl={webgl}
        onMode={(next) => {
          setView(next);
          try {
            window.localStorage.setItem(VIEW_KEY, next);
          } catch {
            // choice applies for this page view
          }
        }}
        fullscreen={fullscreen}
      />
      <div className="relative min-h-0 flex-1">
        {mode === "3d" ? (
          <ErrorBoundary
            area="3D office"
            fallback={(error, reset) => (
              <div className="absolute inset-0">
                <OfficeMap2D onSelect={onSelect} />
                <p
                  role="status"
                  className="absolute bottom-3 left-3 rounded-md bg-card px-3 py-2 text-xs shadow"
                >
                  The 3D view stopped ({error.message}). Showing the map.{" "}
                  <button type="button" className="text-accent underline" onClick={reset}>
                    Try 3D again
                  </button>
                </p>
              </div>
            )}
          >
            <Suspense fallback={<StageLoading />}>
              <div className="absolute inset-0">
                <OfficeCanvas
                  registry={registry}
                  pairs={pairs}
                  night={theme === "dark"}
                  reducedMotion={reducedMotion}
                  onSelect={onSelect}
                  onMissed={() => {
                    select(null);
                  }}
                />
              </div>
              <OfficeLabels registry={registry} onSelect={onSelect} />
            </Suspense>
          </ErrorBoundary>
        ) : (
          <div className="absolute inset-0 overflow-auto p-2">
            <OfficeMap2D onSelect={onSelect} />
          </div>
        )}
        {children}
      </div>
    </div>
  );
}

function StageLoading() {
  return (
    <div
      role="status"
      className="absolute inset-0 flex items-center justify-center text-sm text-muted-foreground"
    >
      Loading the office…
    </div>
  );
}

interface FullscreenState {
  active: boolean;
  supported: boolean;
  toggle: () => void;
}

function useFullscreen(ref: React.RefObject<HTMLDivElement | null>): FullscreenState {
  const [active, setActive] = useState(false);
  useEffect(() => {
    const onChange = () => {
      setActive(document.fullscreenElement === ref.current && ref.current !== null);
    };
    document.addEventListener("fullscreenchange", onChange);
    return () => {
      document.removeEventListener("fullscreenchange", onChange);
    };
  }, [ref]);
  const supported =
    typeof document !== "undefined" && "requestFullscreen" in document.documentElement;
  return {
    active,
    supported,
    toggle: () => {
      if (document.fullscreenElement) void document.exitFullscreen();
      else void ref.current?.requestFullscreen();
    },
  };
}

interface ToolbarProps {
  mode: "3d" | "map";
  webgl: boolean;
  onMode: (mode: "3d" | "map") => void;
  fullscreen: FullscreenState;
}

function OfficeToolbar({ mode, webgl, onMode, fullscreen }: ToolbarProps) {
  const ui = useOfficeUi(
    useShallow((s) => ({
      department: s.department,
      showActivityLabels: s.showActivityLabels,
      showPaths: s.showPaths,
      showWorkstationLabels: s.showWorkstationLabels,
      highlightActive: s.highlightActive,
    })),
  );
  const setDepartment = useOfficeUi((s) => s.setDepartment);
  const toggle = useOfficeUi((s) => s.toggle);
  const send = useOfficeUi((s) => s.send);
  const showAll = useOfficeUi((s) => s.showAll);
  const counts = useExecution(
    useShallow((s) => {
      const views = Object.values(s.agents);
      return { total: views.length, active: views.filter((v) => isActiveState(v.robot)).length };
    }),
  );

  return (
    <div
      role="toolbar"
      aria-label="Office view"
      className="flex shrink-0 flex-wrap items-center gap-1 border-b border-border bg-card px-2 py-1.5 md:px-3"
    >
      <p className="mr-2 text-sm" aria-live="polite">
        <span className="tabular font-semibold">{counts.active}</span>
        <span className="text-muted-foreground"> of {counts.total} agents working</span>
      </p>
      <label className="flex items-center gap-1.5 text-sm">
        <span className="sr-only">Department</span>
        <Select
          className="h-8 w-auto py-0 text-sm"
          value={ui.department}
          onChange={(e) => {
            setDepartment(e.target.value as DepartmentId | "all");
          }}
        >
          <option value="all">All departments</option>
          {DEPARTMENTS.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </Select>
      </label>
      <Divider />
      <ToggleButton
        label="Activity labels"
        icon={Tags}
        pressed={ui.showActivityLabels}
        onClick={() => {
          toggle("showActivityLabels");
        }}
      />
      <ToggleButton
        label="Collaboration paths"
        icon={Waypoints}
        pressed={ui.showPaths}
        onClick={() => {
          toggle("showPaths");
        }}
        disabled={mode === "map"}
      />
      <ToggleButton
        label="Workstation labels"
        icon={Armchair}
        pressed={ui.showWorkstationLabels}
        onClick={() => {
          toggle("showWorkstationLabels");
        }}
        disabled={mode === "map"}
      />
      <ToggleButton
        label="Highlight active agents"
        icon={Sparkles}
        pressed={ui.highlightActive}
        onClick={() => {
          toggle("highlightActive");
        }}
        disabled={mode === "map"}
      />
      <Divider />
      <IconButton
        label="Zoom out"
        icon={ZoomOut}
        disabled={mode === "map"}
        onClick={() => {
          send({ kind: "zoom", factor: 1 / 1.35 });
        }}
      />
      <IconButton
        label="Zoom in"
        icon={ZoomIn}
        disabled={mode === "map"}
        onClick={() => {
          send({ kind: "zoom", factor: 1.35 });
        }}
      />
      <IconButton
        label="Rotate left"
        icon={RotateCcw}
        disabled={mode === "map"}
        onClick={() => {
          send({ kind: "rotate", radians: Math.PI / 8 });
        }}
      />
      <IconButton
        label="Rotate right"
        icon={RotateCw}
        disabled={mode === "map"}
        onClick={() => {
          send({ kind: "rotate", radians: -Math.PI / 8 });
        }}
      />
      <IconButton label="Show all agents" icon={Scan} onClick={showAll} />
      <div className="ml-auto flex items-center gap-1">
        <div
          role="radiogroup"
          aria-label="Office view mode"
          className="flex rounded-md border border-border"
        >
          <button
            type="button"
            role="radio"
            aria-checked={mode === "3d"}
            disabled={!webgl}
            title={webgl ? "3D office" : "3D needs WebGL, which this browser does not provide"}
            onClick={() => {
              onMode("3d");
            }}
            className={cn(
              "flex items-center gap-1 rounded-md px-2 py-1 text-xs disabled:opacity-40",
              mode === "3d" && "bg-muted font-medium",
            )}
          >
            <Box aria-hidden="true" className="size-3.5" /> 3D
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={mode === "map"}
            title="Lightweight map"
            onClick={() => {
              onMode("map");
            }}
            className={cn(
              "flex items-center gap-1 rounded-md px-2 py-1 text-xs",
              mode === "map" && "bg-muted font-medium",
            )}
          >
            <MapIcon aria-hidden="true" className="size-3.5" /> Map
          </button>
        </div>
        {fullscreen.supported ? (
          <IconButton
            label={fullscreen.active ? "Exit fullscreen" : "Fullscreen office"}
            icon={fullscreen.active ? Minimize2 : Maximize2}
            onClick={fullscreen.toggle}
          />
        ) : null}
      </div>
    </div>
  );
}

function Divider() {
  return <span aria-hidden="true" className="mx-1 hidden h-5 w-px bg-border sm:block" />;
}

interface IconButtonProps {
  label: string;
  icon: typeof ZoomIn;
  onClick: () => void;
  disabled?: boolean;
}

function IconButton({ label, icon: Icon, onClick, disabled }: IconButtonProps) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-40"
    >
      <Icon aria-hidden="true" className="size-4" />
    </button>
  );
}

function ToggleButton({
  label,
  icon: Icon,
  pressed,
  onClick,
  disabled,
}: IconButtonProps & { pressed: boolean }) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={pressed}
      title={label}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "rounded-md p-1.5 hover:bg-muted disabled:pointer-events-none disabled:opacity-40",
        pressed
          ? "bg-accent-soft text-accent dark:text-[#93c0ff]"
          : "text-muted-foreground hover:text-foreground",
      )}
    >
      <Icon aria-hidden="true" className="size-4" />
    </button>
  );
}
