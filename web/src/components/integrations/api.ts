import { useCallback, useEffect, useRef, useState } from "react";
import { webActionAuthHeaders } from "../../api/dashboardLaunch";
import { useUiPreferences } from "../../app/UiPreferences";
import "./integrations.css";

import { providers, type Provider, type RemoteItem } from "./workItemTypes";
export { providers, type Provider, type RemoteItem };
export type Resource = { id: string; name: string; url?: string; branch?: string; fork?: boolean };
export type Connection = {
  id: string;
  provider: Provider;
  site: string;
  identity: string;
  revision: number;
  auth: string;
  status: string;
  projects: string[];
  resources: Resource[];
  capabilities: string[];
  renewable?: boolean;
  expires?: number;
};
export type Binding = {
  id: string;
  revision: number;
  connection: string;
  resource: string;
  name: string;
  status: string;
  filters: Record<string, string>;
  labels: Record<string, string>;
  types: Record<string, string>;
  enabled: boolean;
  history: boolean;
  error: string;
  last_success: number;
  last_attempt: number;
  next_sync: number;
  hook_id?: string;
};
export type Direction = "push" | "pull";
export type Repository = {
  connection: string;
  resource: string;
  name: string;
  alias: string;
  branch: string;
  revision: string;
  transport: string;
  fingerprint: string;
  url: string;
};
export type Integrations = {
  project: string;
  connections: Connection[];
  bindings: Binding[];
  items: RemoteItem[];
  repositories: Partial<Record<Direction, Repository>>;
  rules: { key: string; revision: string; status: string; label: string; action: string }[];
  audit: { action: string; outcome?: string; target?: string; after?: string; time: number }[];
};
export type Remote = {
  alias: string;
  direction: Direction;
  host?: string;
  path?: string;
  blocked?: boolean;
  transport?: string;
  matches: { connection: string; resource: string }[];
};
export type Catalog = { remotes: Remote[]; keys: string[]; policy: string };

export function useTr() {
  const { language } = useUiPreferences();
  return (zh: string, en: string) => (language === "zh-CN" ? zh : en);
}
export const settingsUrl = (project: string) =>
  "?" + new URLSearchParams({ project, page: "settings", settings: "integrations" });
export const when = (stamp: number) => (stamp ? new Date(stamp * 1000).toLocaleString() : "—");
export const identity = (a: Connection) => providers[a.provider] + " · " + a.identity + " · " + new URL(a.site).host;

export async function api<T>(project: string, payload?: object): Promise<T> {
  const response = await fetch("/api/projects/" + encodeURIComponent(project) + "/integrations", {
    method: payload ? "POST" : "GET",
    cache: "no-store",
    headers: { ...webActionAuthHeaders(), ...(payload && { "Content-Type": "application/json" }) },
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : response.statusText);
  if (!payload && !Array.isArray(result.items)) throw new Error("Integrations unavailable");
  return result;
}

export function useIntegrations(project: string, allowed = true, boardSeq?: number) {
  const [data, setData] = useState<Integrations>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);
  const reload = useCallback(async () => {
    const stamp = ++seq.current;
    if (!allowed || !project) {
      setData(undefined);
      return;
    }
    try {
      const result = await api<Integrations>(project);
      if (seq.current === stamp) {
        setData(result);
        setError("");
      }
    } catch (e) {
      if (seq.current === stamp) {
        setError(String(e));
        setData(undefined);
      }
    }
  }, [allowed, project]);
  const loading =
    data?.bindings.some((b) => b.enabled && (!b.next_sync || ["refreshing", "loading"].includes(b.status))) ||
    data?.items.some((item) => item.link.runtime_start?.status === "starting");
  useEffect(() => {
    void reload();
    window.addEventListener("focus", reload);
    const timer = window.setInterval(
      () => {
        if (!document.hidden) void reload();
      },
      loading ? 2000 : 30000,
    );
    return () => {
      seq.current++;
      window.clearInterval(timer);
      window.removeEventListener("focus", reload);
    };
  }, [reload, loading, boardSeq]);
  async function act<T = unknown>(body: object): Promise<T | undefined> {
    setBusy(true);
    setError("");
    try {
      const result = await api<T>(project, body);
      await reload();
      return result;
    } catch (e) {
      await reload();
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return { project, data: allowed && data?.project === project ? data : undefined, reload, act, error, busy };
}
export type IntegrationState = ReturnType<typeof useIntegrations>;
