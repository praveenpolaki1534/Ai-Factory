import type { RobotState } from "@/features/execution/model";
import { roleInfo } from "@/features/execution/roles";
import { STATE_LOOK } from "@/features/office/robot-state";
import { cn } from "@/lib/utils";

interface Props {
  role: string;
  state?: RobotState;
  size?: number;
  className?: string;
  /** Decorative by default; pass a label when the avatar is the only identification. */
  label?: string;
}

/** Flat robot portrait matching the 3D robot's head shape, accessory and accent. */
export function RobotAvatar({ role, state, size = 40, className, label }: Props) {
  const info = roleInfo(role);
  const light = state ? STATE_LOOK[state].color : "#CBD5E1";
  const accent = info.accent;
  const head =
    info.head === "dome" ? (
      <path
        d="M10 25c0-8 6.3-13 14-13s14 5 14 13v6H10z"
        fill="#F8FAFC"
        stroke="#CBD5E1"
        strokeWidth="1"
      />
    ) : info.head === "capsule" ? (
      <rect
        x="9"
        y="12"
        width="30"
        height="19"
        rx="9.5"
        fill="#F8FAFC"
        stroke="#CBD5E1"
        strokeWidth="1"
      />
    ) : (
      <rect
        x="10"
        y="12"
        width="28"
        height="19"
        rx="4"
        fill="#F8FAFC"
        stroke="#CBD5E1"
        strokeWidth="1"
      />
    );
  return (
    <svg
      viewBox="0 0 48 48"
      width={size}
      height={size}
      className={cn("shrink-0", className)}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      focusable="false"
    >
      <circle cx="24" cy="24" r="23" fill={accent} opacity="0.14" />
      {/* body */}
      <rect x="14" y="31" width="20" height="12" rx="4" fill="#E2E8F0" />
      <circle cx="24" cy="37" r="2.6" fill={light} />
      {head}
      {/* visor */}
      <rect x="14" y="18" width="20" height="8" rx="4" fill="#0A1E38" />
      <circle cx="19.5" cy="22" r="1.7" fill={accent} />
      <circle cx="28.5" cy="22" r="1.7" fill={accent} />
      <Accessory kind={info.accessory} accent={accent} />
    </svg>
  );
}

function Accessory({
  kind,
  accent,
}: {
  kind: ReturnType<typeof roleInfo>["accessory"];
  accent: string;
}) {
  switch (kind) {
    case "antenna":
      return (
        <>
          <line x1="24" y1="12" x2="24" y2="6" stroke="#94A3B8" strokeWidth="1.5" />
          <circle cx="24" cy="5" r="2.2" fill={accent} />
        </>
      );
    case "headset":
      return (
        <>
          <path d="M9 22a15 13 0 0 1 30 0" fill="none" stroke={accent} strokeWidth="2.2" />
          <rect x="6.5" y="19" width="4" height="7" rx="2" fill={accent} />
          <rect x="37.5" y="19" width="4" height="7" rx="2" fill={accent} />
        </>
      );
    case "goggles":
      return <rect x="12" y="15" width="24" height="3.5" rx="1.75" fill={accent} />;
    case "visor":
      return (
        <rect
          x="12.5"
          y="17"
          width="23"
          height="10"
          rx="5"
          fill="none"
          stroke={accent}
          strokeWidth="1.6"
        />
      );
    case "monocle":
      return <circle cx="28.5" cy="22" r="4.2" fill="none" stroke={accent} strokeWidth="1.6" />;
    case "halo":
      return (
        <ellipse cx="24" cy="8.5" rx="9" ry="2.4" fill="none" stroke={accent} strokeWidth="2" />
      );
    case "crest":
      return <path d="M18 12.5 24 6l6 6.5z" fill={accent} />;
    case "hardhat":
      return <path d="M10 15c0-6 6-9 14-9s14 3 14 9z" fill={accent} />;
    case "ears":
      return (
        <>
          <circle cx="10" cy="15" r="3.5" fill={accent} />
          <circle cx="38" cy="15" r="3.5" fill={accent} />
        </>
      );
    default:
      return null;
  }
}
