import { webActionAuthHeaders } from "./dashboardLaunch";

export async function integrationRequest<T>(project: string, payload?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch("/api/projects/" + encodeURIComponent(project) + "/integrations", {
    method: payload ? "POST" : "GET",
    cache: "no-store",
    signal,
    headers: { ...webActionAuthHeaders(), ...(payload && { "Content-Type": "application/json" }) },
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : response.statusText);
  if (!payload && !Array.isArray(result.items)) throw new Error("Integrations unavailable");
  return result;
}
