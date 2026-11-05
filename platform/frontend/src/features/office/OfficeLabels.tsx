import { memo, useEffect, useRef } from "react";
import { useShallow } from "zustand/react/shallow";

import { roleInfo } from "@/features/execution/roles";
import { useAgent, useExecution } from "@/features/execution/store";
import { DESKS, ZONES, zoneCenter } from "@/features/office/layout";
import { useOfficeUi } from "@/features/office/office-ui";
import { STATE_LOOK } from "@/features/office/robot-state";
import { deskKey, type OfficeRegistry, robotKey, zoneKey } from "@/features/office/scene/registry";
import { cn } from "@/lib/utils";

/**
 * Accessible DOM labels over the canvas: robot status chips (buttons), room names and workstation
 * name plates. The scene's projector positions them; React only re-renders a label when its own
 * agent changes.
 */
export function OfficeLabels({
  registry,
  onSelect,
}: {
  registry: OfficeRegistry;
  onSelect: (role: string) => void;
}) {
  const roles = useExecution(useShallow((s) => Object.keys(s.agents)));
  const showWorkstations = useOfficeUi((s) => s.showWorkstationLabels);

  useEffect(() => {
    for (const zone of ZONES) {
      const c = zoneCenter(zone);
      registry.anchors.set(zoneKey(zone.id), {
        position: [
          c.x,
          0,
          zone.door ? (zone.z0 < 0 ? zone.z0 + 1.2 : zone.z1 - 1.2) : zone.z0 + 1.4,
        ],
        lift: 0,
      });
    }
    for (const desk of DESKS) {
      if (desk.role)
        registry.anchors.set(deskKey(desk.id), { position: [desk.x, 0.8, desk.z], lift: 0.85 });
    }
    return () => {
      for (const zone of ZONES) registry.anchors.delete(zoneKey(zone.id));
      for (const desk of DESKS) registry.anchors.delete(deskKey(desk.id));
    };
  }, [registry]);

  return (
    <div
      className="pointer-events-none absolute inset-0 overflow-hidden"
      aria-label="Agents in the office"
    >
      {ZONES.map((zone) => (
        <Positioned key={zone.id} id={zoneKey(zone.id)} registry={registry}>
          <span className="-translate-x-1/2 rounded bg-white/70 px-1.5 py-0.5 text-[11px] font-medium whitespace-nowrap text-slate-600 dark:bg-slate-900/60 dark:text-slate-300">
            {zone.name}
          </span>
        </Positioned>
      ))}
      {showWorkstations
        ? DESKS.filter((d) => d.role).map((desk) => (
            <Positioned key={desk.id} id={deskKey(desk.id)} registry={registry}>
              <span className="-translate-x-1/2 -translate-y-full rounded border border-slate-300 bg-white px-1.5 py-0.5 text-[10px] whitespace-nowrap text-slate-700 shadow-sm dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200">
                {roleInfo(desk.role ?? "").name}
              </span>
            </Positioned>
          ))
        : null}
      {roles.map((role) => (
        <RobotLabel key={role} role={role} registry={registry} onSelect={onSelect} />
      ))}
    </div>
  );
}

function Positioned({
  id,
  registry,
  children,
}: {
  id: string;
  registry: OfficeRegistry;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    registry.labels.set(id, el);
    return () => {
      registry.labels.delete(id);
    };
  }, [id, registry]);
  return (
    <div
      ref={ref}
      className="absolute top-0 left-0 will-change-transform"
      style={{ visibility: "hidden" }}
    >
      {children}
    </div>
  );
}

const RobotLabel = memo(function RobotLabel({
  role,
  registry,
  onSelect,
}: {
  role: string;
  registry: OfficeRegistry;
  onSelect: (role: string) => void;
}) {
  const view = useAgent(role);
  const showActivity = useOfficeUi((s) => s.showActivityLabels);
  const selected = useOfficeUi((s) => s.selectedRole === role);
  const department = useOfficeUi((s) => s.department);
  const info = roleInfo(role);
  if (!view) return null;
  const look = STATE_LOOK[view.robot];
  const Icon = look.icon;
  const dimmed = department !== "all" && info.department !== department;
  const expanded = selected || (showActivity && look.active);
  // Robots standing by in the lounge get a status dot only; their name and state stay in the
  // accessible name and appear when selected. Keeps the shared lounge readable.
  const quiet = !selected && view.placement === "lounge";
  return (
    <Positioned id={robotKey(role)} registry={registry}>
      <button
        type="button"
        onClick={() => {
          onSelect(role);
        }}
        aria-label={`${info.name}: ${view.label}${view.activity ? `. ${view.activity}` : ""}`}
        aria-pressed={selected}
        className={cn(
          "pointer-events-auto flex -translate-x-1/2 -translate-y-full items-center gap-1 rounded-full border bg-white/95 text-[11px] leading-4 whitespace-nowrap text-slate-800 shadow-sm transition-opacity dark:bg-slate-900/90 dark:text-slate-100",
          quiet ? "p-0.5" : "py-0.5 pr-2 pl-1",
          selected
            ? "border-accent ring-2 ring-accent/40"
            : "border-slate-200 dark:border-slate-700",
          dimmed && "opacity-25",
        )}
      >
        <span
          className="flex size-4 items-center justify-center rounded-full"
          style={{ backgroundColor: look.color }}
        >
          <Icon
            aria-hidden="true"
            className={cn(
              "size-2.5 text-white",
              (view.robot === "working" || view.robot === "thinking") &&
                "motion-safe:animate-pulse",
            )}
          />
        </span>
        {quiet ? null : <span className="font-medium">{expanded ? info.name : view.label}</span>}
        {expanded ? <span className="text-slate-500 dark:text-slate-400">{view.label}</span> : null}
        {expanded && view.progress !== null && view.totals.total > 1 ? (
          <span className="tabular text-slate-500 dark:text-slate-400">
            {view.totals.completed}/{view.totals.total}
          </span>
        ) : null}
      </button>
    </Positioned>
  );
});
