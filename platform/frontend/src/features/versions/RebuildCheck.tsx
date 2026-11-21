/**
 * The export-rebuild check of a source ZIP (FR-DEL-02, 13 §2.23; backend P9 slice 6, P10 slice
 * 16): did a clean sandbox build and start the project from the ZIP alone. The ZIP stays
 * downloadable whatever it finds; this says whether it is self-sufficient.
 */
import { type Schemas } from "@/api/http";
import { StatusBadge, type Tone } from "@/components/status";

type Rebuild = Schemas["RebuildOut"];
type Gate = Schemas["RebuildGateOut"];

const CHECK: Record<Rebuild["status"], { tone: Tone; label: string }> = {
  queued: { tone: "busy", label: "rebuild check queued" },
  running: { tone: "busy", label: "rebuild check running" },
  passed: { tone: "ok", label: "builds and starts on its own" },
  failed: { tone: "fail", label: "does not build on its own" },
  not_run: { tone: "idle", label: "rebuild not checked" },
};

const GATE: Record<Gate["status"], Tone> = {
  pass: "ok",
  warn: "warn",
  fail: "fail",
  error: "warn",
  not_run: "idle",
};

export function RebuildCheck({ rebuild }: { rebuild: Rebuild | null | undefined }) {
  if (!rebuild) return null;
  const check = CHECK[rebuild.status];
  const gates = (rebuild.gates ?? []).filter((g) => g.status !== "not_run");
  return (
    <div className="space-y-1 text-xs" aria-label="Rebuild check">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge tone={check.tone} label={check.label} />
        {gates.map((gate) => (
          <StatusBadge
            key={gate.gate_type}
            tone={GATE[gate.status]}
            label={`${gate.gate_type}: ${gate.status}`}
          />
        ))}
        {rebuild.checked_at ? (
          <span className="text-muted-foreground">
            checked {new Date(rebuild.checked_at).toLocaleString()}
          </span>
        ) : null}
      </div>
      {rebuild.reason ? <p className="text-muted-foreground">{rebuild.reason}</p> : null}
      {gates
        .filter((gate) => gate.reason && gate.status !== "pass")
        .map((gate) => (
          <p key={gate.gate_type} className="text-destructive">
            {gate.gate_type}: {gate.reason}
          </p>
        ))}
    </div>
  );
}
