let cached: boolean | null = null;

/** WebGL available? (No: jsdom, locked-down browsers, disabled GPUs → the 2D office map.) */
export function canUseWebGL(): boolean {
  if (cached !== null) return cached;
  try {
    const canvas = document.createElement("canvas");
    const context = canvas.getContext("webgl2") ?? canvas.getContext("webgl");
    cached = context !== null;
  } catch {
    cached = false;
  }
  return cached;
}
