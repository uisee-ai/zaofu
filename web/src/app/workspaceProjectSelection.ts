import type { WorkspaceProject } from "../api/types";

/** Expand only relative cloud folders. The server checks every path against the binding. */
export function resolveWorkspaceProjectPath(input: string, privateRoot?: string | null): string {
  const path = input.trim();
  if (!privateRoot || !path || path.startsWith("/") || path.startsWith("~")) return path;
  return `${privateRoot.replace(/\/+$/, "")}/${path}`;
}

export function resolveWorkspaceProjectId(
  currentProjectId: string,
  serverActiveProjectId: string,
  projects: WorkspaceProject[],
): string {
  const registeredIds = new Set(projects.map((project) => project.project_id));
  if (registeredIds.has(currentProjectId)) return currentProjectId;
  if (registeredIds.has(serverActiveProjectId)) return serverActiveProjectId;
  return projects[0]?.project_id ?? "";
}
