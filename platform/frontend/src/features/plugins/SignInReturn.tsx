/**
 * Where a plugin's sign-in comes back (/settings/plugins/oauth?grant=… or ?error=…), in the popup
 * the connect wizard opened: it tells the wizard (same origin only) and closes. Opened as a tab
 * instead (a blocked popup), it says where to continue.
 */
import { CircleAlert, Check } from "lucide-react";
import { useEffect } from "react";
import { Link, useSearchParams } from "react-router";

import { SIGN_IN_MESSAGE } from "@/features/plugins/connect";

const ERRORS: Record<string, string> = {
  signed_out: "Your session with the platform ended. Sign in to the platform and try again.",
  invalid: "This sign-in link is no longer valid (it was used, expired or is not yours).",
};

export function SignInReturn() {
  const [params] = useSearchParams();
  const grant = params.get("grant");
  const error = params.get("error");
  const popup = typeof window !== "undefined" && window.opener !== null && window.opener !== window;

  useEffect(() => {
    if (!popup) return;
    try {
      (window.opener as Window).postMessage(
        { type: SIGN_IN_MESSAGE, grant, error },
        window.location.origin,
      );
    } catch {
      return; // the opener went away: the page below says what to do
    }
    if (!error) {
      window.setTimeout(() => {
        window.close();
      }, 400);
    }
  }, [popup, grant, error]);

  return (
    <main className="flex min-h-screen items-center justify-center bg-background p-6">
      <div className="w-full max-w-sm space-y-3 rounded-xl border border-border bg-card p-6 text-center shadow-sm">
        <span
          className={
            error
              ? "mx-auto flex size-10 items-center justify-center rounded-full bg-amber-100 text-amber-700"
              : "mx-auto flex size-10 items-center justify-center rounded-full bg-emerald-100 text-emerald-700"
          }
        >
          {error ? (
            <CircleAlert aria-hidden="true" className="size-5" />
          ) : (
            <Check aria-hidden="true" className="size-5" />
          )}
        </span>
        <h1 className="text-lg font-semibold">{error ? "Sign-in not completed" : "Signed in"}</h1>
        <p className="text-sm text-muted-foreground">
          {error
            ? (ERRORS[error] ?? "The sign-in did not complete.")
            : popup
              ? "You can close this window; the platform is checking the server."
              : "Go back to the plugins page to finish connecting the server."}
        </p>
        {!popup ? (
          <Link to="/settings/plugins" className="text-sm font-medium text-accent hover:underline">
            Plugins and integrations
          </Link>
        ) : null}
      </div>
    </main>
  );
}
