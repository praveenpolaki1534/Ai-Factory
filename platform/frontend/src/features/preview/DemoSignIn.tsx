import { Copy, Eye, EyeOff, KeyRound } from "lucide-react";
import { useState } from "react";

import type { PreviewSession } from "@/api/contract";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Popover } from "@/components/ui/popover";

/**
 * How to sign in to the preview: the account the generated app seeds from its own example
 * settings (`.env.example`, e.g. `SUPERADMIN_EMAIL` and `SUPERADMIN_PASSWORD`). Each app has
 * its own: an app built before the starter kit does not use the kit's defaults. Nothing when the
 * app seeds no account.
 */
export function DemoSignIn({ sessions }: { sessions: readonly PreviewSession[] }) {
  const account = sessions.find((s) => s.sign_in)?.sign_in;
  const [shown, setShown] = useState(false);
  if (!account) return null;

  const copy = (label: string, value: string) => {
    void navigator.clipboard
      .writeText(value)
      .then(() => {
        toast.ok(`${label} copied`);
      })
      .catch(() => {
        toast.error(`Could not copy the ${label.toLowerCase()}`, "Select it and copy it instead.");
      });
  };

  return (
    <Popover
      label="Demo sign-in"
      className="w-80"
      trigger={(props) => (
        <Button {...props} size="sm" variant="ghost" title="How to sign in to this preview">
          <KeyRound aria-hidden="true" className="size-4" />
          <span className="hidden lg:inline">Demo sign-in</span>
        </Button>
      )}
    >
      {() => (
        <div className="space-y-3 p-4 text-sm">
          <p className="font-medium">Sign in to this preview</p>
          <p className="text-xs text-muted-foreground">
            The account this application creates for itself from its example settings
            (.env.example). Change it before a real deployment.
          </p>
          <dl className="space-y-2">
            <div className="space-y-0.5">
              <dt className="text-xs text-muted-foreground">Email</dt>
              <dd className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate font-mono text-xs">{account.email}</span>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label="Copy the email"
                  onClick={() => {
                    copy("Email", account.email);
                  }}
                >
                  <Copy aria-hidden="true" className="size-3.5" />
                </Button>
              </dd>
            </div>
            <div className="space-y-0.5">
              <dt className="text-xs text-muted-foreground">Password</dt>
              <dd className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate font-mono text-xs">
                  {shown ? account.password : "•".repeat(Math.min(account.password.length, 16))}
                </span>
                <span className="flex shrink-0">
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={shown ? "Hide the password" : "Show the password"}
                    onClick={() => {
                      setShown((value) => !value);
                    }}
                  >
                    {shown ? (
                      <EyeOff aria-hidden="true" className="size-3.5" />
                    ) : (
                      <Eye aria-hidden="true" className="size-3.5" />
                    )}
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label="Copy the password"
                    onClick={() => {
                      copy("Password", account.password);
                    }}
                  >
                    <Copy aria-hidden="true" className="size-3.5" />
                  </Button>
                </span>
              </dd>
            </div>
          </dl>
        </div>
      )}
    </Popover>
  );
}
