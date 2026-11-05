import { useMutation } from "@tanstack/react-query";

import { api, ApiProblem, call } from "@/api/http";
import { Button } from "@/components/ui/button";
import type { Me } from "@/features/session/queries";

/** Shown until the account's email address is confirmed (13 §2.1 /auth/email/verify). */
export function VerifyBanner({ me }: { me: Me }) {
  const send = useMutation({
    mutationFn: () => call(api.POST("/api/v1/auth/email/verify/send")),
  });
  if (me.user.email_verified_at) return null;
  const message = send.isSuccess
    ? `We sent a new link to ${me.user.email}. Older links no longer work.`
    : send.error instanceof ApiProblem
      ? (send.error.problem?.detail ?? send.error.message)
      : `Confirm your email address. We sent a link to ${me.user.email}.`;
  return (
    <div
      role="status"
      className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-muted px-4 py-2 text-sm md:px-8"
    >
      <span>{message}</span>
      {send.isSuccess ? null : (
        <Button
          variant="outline"
          size="sm"
          disabled={send.isPending}
          onClick={() => {
            send.mutate();
          }}
        >
          {send.isPending ? "Sending…" : "Send a new link"}
        </Button>
      )}
    </div>
  );
}
