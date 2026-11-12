import type { SessionContextValue } from "@/features/session/org-context";

export const TEST_ORG = "01a1a7f7-3080-74e4-9f43-033752341ca7";

export type TestRole = "owner" | "admin" | "member" | "viewer";

/** A signed-in session for pages rendered without the app shell. */
export function sessionValue(role: TestRole = "owner"): SessionContextValue {
  const org = { id: TEST_ORG, name: "Ada Co", slug: "ada-co", role };
  return {
    me: {
      user: {
        id: "u1",
        email: "ada@example.test",
        display_name: "Ada",
        is_platform_admin: false,
        email_verified_at: "2026-11-10T10:00:00.000Z",
        default_organization_id: TEST_ORG,
        settings: {},
        created_at: "2026-11-10T10:00:00.000Z",
      },
      organizations: [org],
    },
    org,
    selectOrg: () => undefined,
  };
}
