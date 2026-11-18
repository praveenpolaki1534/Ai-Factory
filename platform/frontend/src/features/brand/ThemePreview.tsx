import type { CSSProperties, ReactNode } from "react";

import { initials, type Mode, paletteOf } from "@/features/brand/palette";
import type { Palette, ThemeInfo } from "@/features/brand/queries";
import { fontStack } from "@/features/brand/theme-fonts";

/**
 * Miniatures of the generated application, drawn from a theme's own tokens and fonts: the
 * starter kit's dashboard and its sign-in page. Every size is in `em` of a font size that
 * follows the container's width (`cqw`), so a miniature looks the same in a card and in the
 * large preview. They are pictures: hidden from assistive technology, never focusable.
 */

/** The theme's radius (px in the application, 14 px per em there) in `em`. */
function em(px: number): string {
  return `${String(Math.round((px / 14) * 100) / 100)}em`;
}

function Mark({
  appName,
  logoUrl,
  palette,
  radius,
  size,
}: {
  appName: string;
  logoUrl: string | null;
  palette: Palette;
  radius: number;
  size: string;
}) {
  const box: CSSProperties = { width: size, height: size, flex: "none" };
  if (logoUrl) {
    return (
      <img
        src={logoUrl}
        alt=""
        style={{ ...box, borderRadius: em(radius * 0.6), objectFit: "contain" }}
      />
    );
  }
  return (
    <span
      style={{
        ...box,
        display: "grid",
        placeItems: "center",
        borderRadius: em(radius * 0.9),
        background: palette.hero_from,
        color: palette.on_hero,
        fontWeight: 700,
        fontSize: `calc(${size} * 0.42)`,
        lineHeight: 1,
      }}
    >
      {initials(appName)}
    </span>
  );
}

const NAV = ["Dashboard", "Projects", "People", "Reports", "Settings"];
const STATS: readonly (readonly [string, string, string])[] = [
  ["Active users", "1,284", "+12%"],
  ["Completed", "87%", "+4%"],
  ["Open items", "36", "−8%"],
];
const BARS = [42, 68, 55, 80, 62, 91, 74, 58, 86];
/** What the sign-in panel lists when the product names nothing (the kit's own defaults). */
const DEFAULT_HIGHLIGHTS = [
  "Secure sign-in with roles and permissions",
  "Works on desktop, tablet and phone",
  "Clear dashboards and reports",
];

interface MockProps {
  theme: ThemeInfo;
  mode: Mode;
  appName: string;
  /** The real logo; without it, the monogram the platform would draw. */
  logoUrl?: string | null;
  className?: string | undefined;
}

/** Scales its content with its own width: 1em = 2.5% of it. */
function Frame({ children, className }: { children: ReactNode; className?: string | undefined }) {
  return (
    <div aria-hidden="true" className={className} style={{ containerType: "inline-size" }}>
      {children}
    </div>
  );
}

/** The signed-in shell: sidebar with the logo and navigation, top bar, stats and a chart. */
export function AppMock({ theme, mode, appName, logoUrl = null, className }: MockProps) {
  const p = paletteOf(theme, mode);
  const heading = fontStack(theme.heading);
  const r = theme.radius;
  const card: CSSProperties = {
    background: p.surface,
    border: `1px solid ${p.border}`,
    borderRadius: em(r),
  };
  return (
    <Frame className={className}>
      <div
        style={{
          fontSize: "2.5cqw",
          fontFamily: fontStack(theme.body),
          color: p.text,
          background: p.bg,
          display: "grid",
          gridTemplateColumns: "27% 1fr",
          aspectRatio: "16 / 10",
          overflow: "hidden",
          lineHeight: 1.45,
        }}
      >
        <div
          style={{
            background: p.sidebar_bg,
            borderRight: `1px solid ${p.sidebar_border}`,
            padding: "0.9em 0.6em",
            display: "flex",
            flexDirection: "column",
            gap: "0.7em",
            minWidth: 0,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "0.45em", minWidth: 0 }}>
            <Mark appName={appName} logoUrl={logoUrl} palette={p} radius={r} size="1.7em" />
            <span
              style={{
                fontFamily: heading,
                fontWeight: 700,
                color: p.sidebar_text_strong,
                fontSize: "0.85em",
                whiteSpace: "nowrap",
                overflow: "hidden",
                textOverflow: "ellipsis",
              }}
            >
              {appName}
            </span>
          </div>
          <span
            style={{
              fontSize: "0.5em",
              letterSpacing: "0.08em",
              textTransform: "uppercase",
              fontWeight: 700,
              color: p.sidebar_section,
              padding: "0 1em",
            }}
          >
            Workspace
          </span>
          <div style={{ display: "grid", gap: "0.2em" }}>
            {NAV.map((label, index) => (
              <span
                key={label}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "0.5em",
                  padding: "0.4em 0.55em",
                  borderRadius: em(r * 0.6),
                  fontSize: "0.68em",
                  fontWeight: 560,
                  background: index === 0 ? p.sidebar_active_bg : "transparent",
                  color: index === 0 ? p.sidebar_active_text : p.sidebar_text,
                }}
              >
                <span
                  style={{
                    width: "0.85em",
                    height: "0.85em",
                    borderRadius: "0.25em",
                    border: "0.13em solid currentColor",
                    flex: "none",
                  }}
                />
                {label}
              </span>
            ))}
          </div>
        </div>
        <div style={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: "0.6em",
              padding: "0.5em 0.9em",
              background: p.surface,
              borderBottom: `1px solid ${p.border}`,
            }}
          >
            <span
              style={{
                width: "45%",
                padding: "0.35em 0.8em",
                borderRadius: em(r),
                background: p.surface_2,
                border: `1px solid ${p.border}`,
                fontSize: "0.6em",
                color: p.text_muted,
              }}
            >
              Search…
            </span>
            <span
              style={{
                marginLeft: "auto",
                width: "1.5em",
                height: "1.5em",
                borderRadius: "999px",
                background: p.primary_soft,
                border: `1px solid ${p.border}`,
              }}
            />
          </div>
          <div style={{ padding: "0.9em", display: "grid", gap: "0.7em" }}>
            <div
              style={{
                display: "flex",
                alignItems: "flex-end",
                justifyContent: "space-between",
                gap: "0.5em",
              }}
            >
              <div style={{ minWidth: 0 }}>
                <div
                  style={{
                    fontFamily: heading,
                    fontWeight: 650,
                    fontSize: "1.15em",
                    lineHeight: 1.2,
                  }}
                >
                  Good morning, Sam
                </div>
                <div style={{ fontSize: "0.6em", color: p.text_muted }}>
                  Here is what is happening today.
                </div>
              </div>
              <span
                style={{
                  background: p.primary,
                  color: p.on_primary,
                  borderRadius: em(r),
                  padding: "0.45em 0.85em",
                  fontSize: "0.6em",
                  fontWeight: 650,
                  whiteSpace: "nowrap",
                }}
              >
                + New
              </span>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: "0.5em" }}>
              {STATS.map(([label, value, trend]) => (
                <div
                  key={label}
                  style={{ ...card, padding: "0.55em 0.65em", display: "grid", gap: "0.15em" }}
                >
                  <span style={{ fontSize: "0.55em", color: p.text_muted }}>{label}</span>
                  <span style={{ fontFamily: heading, fontWeight: 700, fontSize: "1em" }}>
                    {value}
                  </span>
                  <span
                    style={{
                      justifySelf: "start",
                      fontSize: "0.5em",
                      fontWeight: 650,
                      color: p.primary,
                      background: p.primary_soft,
                      borderRadius: "999px",
                      padding: "0.1em 0.55em",
                    }}
                  >
                    {trend}
                  </span>
                </div>
              ))}
            </div>
            <div style={{ ...card, padding: "0.6em 0.7em", display: "grid", gap: "0.45em" }}>
              <span style={{ fontSize: "0.6em", fontWeight: 650 }}>Activity this week</span>
              <div
                style={{ display: "flex", alignItems: "flex-end", gap: "0.35em", height: "4.4em" }}
              >
                {BARS.map((height, index) => (
                  <span
                    key={`${String(index)}-${String(height)}`}
                    style={{
                      flex: 1,
                      height: `${String(height)}%`,
                      borderRadius: "0.22em 0.22em 0 0",
                      // One colour, today's bar full: a calm chart, as professional dashboards do.
                      background: p.primary,
                      opacity: index === BARS.length - 1 ? 1 : 0.32,
                    }}
                  />
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>
    </Frame>
  );
}

/**
 * The sign-in page as the starter kit builds it: the brand panel (the deep brand colour, a faint
 * grid that fades out, the logo and name, the tagline as the headline, the product's highlights
 * and a footer) beside the form.
 */
export function SignInMock({
  theme,
  mode,
  appName,
  tagline,
  highlights = [],
  logoUrl = null,
  className,
}: MockProps & { tagline: string | null; highlights?: readonly string[] }) {
  const p = paletteOf(theme, mode);
  const heading = fontStack(theme.heading);
  const r = theme.radius;
  const lines = highlights.length > 0 ? highlights : DEFAULT_HIGHLIGHTS;
  const input: CSSProperties = {
    height: "1.9em",
    border: `1px solid ${p.border_strong}`,
    borderRadius: em(r * 0.8),
    background: p.surface,
  };
  return (
    <Frame className={className}>
      <div
        style={{
          fontSize: "2.5cqw",
          fontFamily: fontStack(theme.body),
          color: p.text,
          background: p.surface,
          display: "grid",
          gridTemplateColumns: "50% 1fr",
          aspectRatio: "16 / 10",
          overflow: "hidden",
          lineHeight: 1.45,
        }}
      >
        <div
          style={{
            position: "relative",
            background: `linear-gradient(160deg, ${p.hero_from}, ${p.hero_to})`,
            color: p.on_hero,
            padding: "1.4em 1.6em",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            overflow: "hidden",
          }}
        >
          <span
            style={{
              position: "absolute",
              inset: 0,
              backgroundImage:
                "linear-gradient(rgba(255,255,255,0.07) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.07) 1px, transparent 1px)",
              backgroundSize: "2.2em 2.2em",
              maskImage: "radial-gradient(ellipse at 20% 30%, #000 20%, transparent 75%)",
              WebkitMaskImage: "radial-gradient(ellipse at 20% 30%, #000 20%, transparent 75%)",
            }}
          />
          <span
            style={{
              position: "relative",
              display: "flex",
              alignItems: "center",
              gap: "0.45em",
              fontFamily: heading,
              fontWeight: 700,
              fontSize: "0.78em",
            }}
          >
            <span
              style={{
                display: "grid",
                padding: "0.1em",
                borderRadius: em(r * 0.7),
                background: "rgba(255,255,255,0.08)",
                boxShadow: "0 0 0 1px rgba(255,255,255,0.24)",
              }}
            >
              <Mark appName={appName} logoUrl={logoUrl} palette={p} radius={r} size="1.75em" />
            </span>
            {appName}
          </span>
          <span style={{ position: "relative", display: "grid", gap: "0.7em" }}>
            <span
              style={{
                fontFamily: heading,
                fontWeight: 650,
                fontSize: "1.25em",
                lineHeight: 1.2,
              }}
            >
              {tagline ?? `Welcome to ${appName}`}
            </span>
            <span style={{ display: "grid", gap: "0.45em" }}>
              {lines.map((line) => (
                <span
                  key={line}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "0.5em",
                    fontSize: "0.62em",
                  }}
                >
                  <span
                    style={{
                      display: "grid",
                      placeItems: "center",
                      flex: "none",
                      width: "1.55em",
                      height: "1.55em",
                      borderRadius: "999px",
                      background: "rgba(255,255,255,0.14)",
                      fontSize: "0.85em",
                    }}
                  >
                    ✓
                  </span>
                  {line}
                </span>
              ))}
            </span>
          </span>
          <span style={{ position: "relative", fontSize: "0.5em", opacity: 0.7 }}>
            © {new Date().getFullYear()} {appName}
          </span>
        </div>
        <div
          style={{
            padding: "1.6em 2.2em",
            display: "grid",
            alignContent: "center",
            gap: "0.55em",
          }}
        >
          <span style={{ fontFamily: heading, fontWeight: 650, fontSize: "1.3em" }}>Sign in</span>
          <span style={{ fontSize: "0.62em", color: p.text_muted }}>
            Welcome back to {appName}.
          </span>
          {["Email", "Password"].map((label) => (
            <span key={label} style={{ display: "grid", gap: "0.25em" }}>
              <span style={{ fontSize: "0.55em", fontWeight: 600 }}>{label}</span>
              <span style={input} />
            </span>
          ))}
          <span
            style={{
              marginTop: "0.3em",
              background: p.primary,
              color: p.on_primary,
              borderRadius: em(r * 0.8),
              padding: "0.55em",
              textAlign: "center",
              fontSize: "0.68em",
              fontWeight: 650,
            }}
          >
            Sign in
          </span>
          <span style={{ fontSize: "0.58em", color: p.text_muted }}>
            New here? <span style={{ color: p.primary, fontWeight: 600 }}>Create an account</span>
          </span>
        </div>
      </div>
    </Frame>
  );
}

/** A theme's colours at a glance: primary, accent, sidebar and background. */
export function Swatches({ theme, mode }: { theme: ThemeInfo; mode: Mode }) {
  const p = paletteOf(theme, mode);
  return (
    <span aria-hidden="true" className="flex items-center -space-x-1">
      {[p.primary, p.accent, p.sidebar_bg, p.bg].map((color, index) => (
        <span
          key={`${String(index)}-${color}`}
          className="size-4 rounded-full border-2 border-card"
          style={{ background: color }}
        />
      ))}
    </span>
  );
}
