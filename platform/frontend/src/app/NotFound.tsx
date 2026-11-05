import { Link } from "react-router";

import { EmptyState } from "@/components/status";

export function NotFound() {
  return (
    <div className="p-8">
      <EmptyState
        title="Page not found"
        action={
          <Link className="underline" to="/">
            Go to the dashboard
          </Link>
        }
      />
    </div>
  );
}
