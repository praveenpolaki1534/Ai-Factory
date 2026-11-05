/**
 * Emailed links carry their one-time token in the URL fragment (`#token=…`): browsers never send
 * fragments to servers, so tokens stay out of access logs and `Referer` headers (backend
 * `aifp/iam/tokens.py`). Pages read the token once, then remove it from the address bar.
 */
const INVITE_KEY = "aifp.invite";

export function tokenFromHash(hash: string): string | null {
  const params = new URLSearchParams(hash.startsWith("#") ? hash.slice(1) : hash);
  const token = params.get("token");
  return token && /^[A-Za-z0-9_-]{16,128}$/.test(token) ? token : null;
}

/** An invitation token survives a detour through sign-in within the same tab only. */
export function rememberInvite(token: string) {
  try {
    window.sessionStorage.setItem(INVITE_KEY, token);
  } catch {
    // the user can open the link again
  }
}

export function rememberedInvite(): string | null {
  try {
    return window.sessionStorage.getItem(INVITE_KEY);
  } catch {
    return null;
  }
}

export function forgetInvite() {
  try {
    window.sessionStorage.removeItem(INVITE_KEY);
  } catch {
    // nothing stored
  }
}
