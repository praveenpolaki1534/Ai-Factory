/** Session list helpers. */

const BROWSERS: readonly [string, string][] = [
  ["Edg/", "Edge"],
  ["OPR/", "Opera"],
  ["Firefox/", "Firefox"],
  ["Chrome/", "Chrome"],
  ["Safari/", "Safari"],
];

const SYSTEMS: readonly [string, string][] = [
  ["Windows", "Windows"],
  ["iPhone", "iOS"],
  ["iPad", "iOS"],
  ["Mac OS X", "macOS"],
  ["Macintosh", "macOS"],
  ["Android", "Android"],
  ["Linux", "Linux"],
];

const SCRIPT = /curl|python|node|axios|go-http/i;

/** "Chrome on Windows" from a user agent; the raw string stays in the title. */
export function describeAgent(ua: string | null): string {
  if (!ua) return "Unknown device";
  // Order matters: Edge and Opera also send "Chrome/", Chrome also sends "Safari/".
  const browser =
    BROWSERS.find(([token]) => ua.includes(token))?.[1] ?? (SCRIPT.test(ua) ? "Script" : "Browser");
  const os = SYSTEMS.find(([token]) => ua.includes(token))?.[1];
  return os ? `${browser} on ${os}` : browser;
}
