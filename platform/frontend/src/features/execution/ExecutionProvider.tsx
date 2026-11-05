import { type ReactNode, useState } from "react";

import {
  createExecutionStore,
  ExecutionContext,
  type ExecutionStore,
} from "@/features/execution/store";
import { useExecutionFeed } from "@/features/execution/useExecutionFeed";

/**
 * Live execution state for one project. Mount it once per project (key it by project id) so every
 * view in the workspace shares one REST snapshot and one SSE connection.
 */
export function ExecutionProvider({
  projectId,
  children,
}: {
  projectId: string;
  children: ReactNode;
}) {
  const [store] = useState(() => createExecutionStore(projectId));
  return (
    <ExecutionContext.Provider value={store}>
      <Feed store={store} projectId={projectId} />
      {children}
    </ExecutionContext.Provider>
  );
}

function Feed({ store, projectId }: { store: ExecutionStore; projectId: string }) {
  useExecutionFeed(store, projectId);
  return null;
}

/** A store fed by something other than the API (the isolated demo replay). */
export function StaticExecutionProvider({
  store,
  children,
}: {
  store: ExecutionStore;
  children: ReactNode;
}) {
  return <ExecutionContext.Provider value={store}>{children}</ExecutionContext.Provider>;
}
