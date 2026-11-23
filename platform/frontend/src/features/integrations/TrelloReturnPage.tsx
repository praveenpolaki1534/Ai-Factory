/**
 * Where Trello's authorization page sends the person back (E7): the token is in the URL's
 * fragment, which never reaches a server. It is connected like a pasted token, and the address
 * is replaced at once so the token does not stay in the browser's history.
 */
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { ProblemAlert } from "@/components/status";
import { useConnectionActions, useSignInOptions } from "@/features/integrations/queries";
import { useSession } from "@/features/session/org-context";

function tokenFromFragment(): string | null {
  const fragment = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const token = fragment.get("token");
  return token && /^[A-Za-z0-9]{20,200}$/.test(token) ? token : null;
}

export function TrelloReturnPage() {
  const { org } = useSession();
  const orgId = org?.id ?? "";
  const navigate = useNavigate();
  const options = useSignInOptions();
  const { create } = useConnectionActions(orgId);
  const [token] = useState(tokenFromFragment);
  const sent = useRef(false);
  const key = options.data?.items.find((o) => o.provider === "trello")?.api_key ?? null;
  useEffect(() => {
    // The token leaves the address bar before anything else happens.
    window.history.replaceState(null, "", window.location.pathname);
  }, []);
  useEffect(() => {
    if (!token || !key || !orgId || sent.current) return;
    sent.current = true;
    create.mutate(
      { provider: "trello", name: null, base_url: null, username: key, token },
      {
        onSuccess: () => {
          void navigate("/settings/integrations", { replace: true });
        },
      },
    );
  }, [token, key, orgId, create, navigate]);
  return (
    <div className="max-w-xl space-y-4">
      <h1 className="text-2xl font-semibold md:text-[1.75rem]">Connecting Trello…</h1>
      {!token ? (
        <p role="alert" className="text-sm text-destructive">
          Trello did not send a token back. The sign-in may have been cancelled.
        </p>
      ) : null}
      {options.isSuccess && !key ? (
        <p role="alert" className="text-sm text-destructive">
          This platform has no Trello API key, so Trello cannot be signed in to here.
        </p>
      ) : null}
      {create.error ? <ProblemAlert error={create.error} /> : null}
      <Link to="/settings/integrations" className="text-sm underline">
        Back to Integrations
      </Link>
    </div>
  );
}
