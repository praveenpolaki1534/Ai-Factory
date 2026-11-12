/** A task's landed changes, its artifacts and skip (13 §2.11). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import { executionKeys } from "@/features/execution/queries";

export type TaskDiff = Schemas["TaskDiffOut"];
export type Artifact = Schemas["ArtifactOut"];

export function useTaskDiff(projectId: string, taskId: string, enabled: boolean) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/tasks/{task_id}/diff");
  const query = useQuery({
    queryKey: ["project", projectId, "task", taskId, "diff"],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/tasks/{task_id}/diff", {
          params: {
            path: { project_id: projectId, task_id: taskId },
            query: { format: "structured" },
          },
          signal,
        }),
      ),
    enabled: enabled && canTry(available),
  });
  return { available, query };
}

export function useTaskArtifacts(projectId: string, taskId: string, enabled: boolean) {
  const available = useEndpoint("GET /api/v1/projects/{project_id}/tasks/{task_id}/artifacts");
  const query = useQuery({
    queryKey: ["project", projectId, "task", taskId, "artifacts"],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/tasks/{task_id}/artifacts", {
          params: { path: { project_id: projectId, task_id: taskId }, query: { limit: 100 } },
          signal,
        }),
      ),
    enabled: enabled && canTry(available),
  });
  return { available, query };
}

export function useArtifact(projectId: string, taskId: string, artifactId: string | null) {
  return useQuery({
    queryKey: ["project", projectId, "task", taskId, "artifact", artifactId],
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/tasks/{task_id}/artifacts/{artifact_id}", {
          params: {
            path: { project_id: projectId, task_id: taskId, artifact_id: artifactId ?? "" },
          },
          signal,
        }),
      ),
    enabled: artifactId !== null,
  });
}

/** Skip a task (maintainers). Mandatory tasks need `force` and a reason; coverage records the gap. */
export function useSkipTask(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint("POST /api/v1/projects/{project_id}/tasks/{task_id}/skip");
  return {
    available,
    mutation: useMutation({
      mutationFn: ({
        taskId,
        reason,
        force,
      }: {
        taskId: string;
        reason: string | null;
        force: boolean;
      }) =>
        call(
          api.POST("/api/v1/projects/{project_id}/tasks/{task_id}/skip", {
            params: { path: { project_id: projectId, task_id: taskId } },
            body: { reason, force },
          }),
        ),
      onSettled: () =>
        Promise.all([
          client.invalidateQueries({ queryKey: ["project", projectId, "tasks"] }),
          client.invalidateQueries({ queryKey: executionKeys.runs(projectId) }),
        ]),
    }),
  };
}

/** 13 §2.11: skip is `proj:maintainer`. */
export function canSkip(role: string | null | undefined): boolean {
  return role === "maintainer";
}
