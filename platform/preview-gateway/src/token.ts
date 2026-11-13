/**
 * Preview exchange tokens (09 SC-35, 08 §D4): a compact JWS signed with EdDSA (Ed25519) by the
 * api. The gateway holds only public keys and checks the signature, the audience, the expiry and
 * that the token is for the preview whose host it arrived on. Each token is accepted once.
 */
import { createPublicKey, verify, type KeyObject } from "node:crypto";

export const AUDIENCE = "preview";
/** Tokens live at most this long, whatever they claim (09 SC-35). */
export const MAX_TTL_S = 15 * 60;
const CLOCK_SKEW_S = 30;
/** The JWT subject claim: the user the token was issued to. */
const SUBJECT_CLAIM = "sub";

export interface Claims {
  pid: string;
  jti: string;
  exp: number;
  /** The user the token was issued to (`sub`). */
  subject: string;
}

export type TokenFailure =
  "malformed" | "bad_signature" | "wrong_audience" | "expired" | "wrong_preview" | "replayed";

/** Public keys as configured: the raw 32 bytes in base64 (standard or URL-safe). */
export function loadVerifyKeys(values: readonly string[]): KeyObject[] {
  return values.map((value) => {
    const raw = Buffer.from(value.replace(/-/g, "+").replace(/_/g, "/"), "base64");
    if (raw.length !== 32) throw new Error("A preview verify key is not 32 bytes of base64");
    return createPublicKey({
      key: { kty: "OKP", crv: "Ed25519", x: raw.toString("base64url") },
      format: "jwk",
    });
  });
}

function decodeJson(segment: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(Buffer.from(segment, "base64url").toString("utf8"));
    return typeof value === "object" && value !== null && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

/** Remembers used token ids until they would have expired anyway. */
export class UsedTokens {
  private readonly seen = new Map<string, number>();

  /** True the first time `jti` is seen. */
  use(jti: string, exp: number, nowS: number): boolean {
    for (const [id, until] of this.seen) if (until <= nowS) this.seen.delete(id);
    if (this.seen.has(jti)) return false;
    this.seen.set(jti, exp + CLOCK_SKEW_S);
    return true;
  }
}

export function verifyToken(
  token: string,
  keys: readonly KeyObject[],
  previewId: string,
  used: UsedTokens,
  nowS: number,
): Claims | TokenFailure {
  const parts = token.split(".");
  const [header, payload, signature] = parts;
  if (parts.length !== 3 || !header || !payload || !signature) return "malformed";
  const head = decodeJson(header);
  if (head?.alg !== "EdDSA") return "malformed";
  const data = Buffer.from(`${header}.${payload}`, "ascii");
  const sig = Buffer.from(signature, "base64url");
  if (!keys.some((key) => verify(null, data, key, sig))) return "bad_signature";
  const claims = decodeJson(payload);
  if (claims === null) return "malformed";
  const { aud, pid, jti, exp, iat } = claims;
  const subject = claims[SUBJECT_CLAIM];
  if (
    typeof pid !== "string" ||
    typeof jti !== "string" ||
    typeof exp !== "number" ||
    typeof iat !== "number" ||
    typeof subject !== "string"
  ) {
    return "malformed";
  }
  if (aud !== AUDIENCE) return "wrong_audience";
  if (exp <= nowS || exp - iat > MAX_TTL_S || iat > nowS + CLOCK_SKEW_S) return "expired";
  if (pid !== previewId) return "wrong_preview";
  if (!used.use(jti, exp, nowS)) return "replayed";
  return { pid, jti, exp, subject };
}
