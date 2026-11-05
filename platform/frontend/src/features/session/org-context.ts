import { createContext, useContext } from "react";

import type { Me, OrgWithRole } from "@/features/session/queries";

export interface SessionContextValue {
  me: Me;
  org: OrgWithRole | null;
  selectOrg: (orgId: string) => void;
}

export const SessionContext = createContext<SessionContextValue | null>(null);

/** The signed-in user and the selected organization (inside the authenticated shell only). */
export function useSession(): SessionContextValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession must be used inside the authenticated app shell");
  return value;
}

const ORG_KEY = "aifp.org";

export function storedOrgId(): string | null {
  try {
    return window.localStorage.getItem(ORG_KEY);
  } catch {
    return null;
  }
}

export function storeOrgId(orgId: string) {
  try {
    window.localStorage.setItem(ORG_KEY, orgId);
  } catch {
    // selection still applies for this page view
  }
}

/** Stored choice if still a member, else the user's default org, else the first one. */
export function pickOrg(me: Me, preferred: string | null): OrgWithRole | null {
  const orgs = me.organizations;
  return (
    orgs.find((o) => o.id === preferred) ??
    orgs.find((o) => o.id === me.user.default_organization_id) ??
    orgs[0] ??
    null
  );
}
