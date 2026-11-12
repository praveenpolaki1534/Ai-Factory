import type { ReactNode } from "react";

import { SessionContext } from "@/features/session/org-context";
import { sessionValue, type TestRole } from "@/test/session-value";

export function WithSession({ role, children }: { role?: TestRole; children: ReactNode }) {
  return <SessionContext.Provider value={sessionValue(role)}>{children}</SessionContext.Provider>;
}
