import { useEffect, useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import { MAIN_BOT_PROVIDERS } from "./types";
import { useUiPreferences } from "../../app/UiPreferences";

export type Backend = {
  id: string; available: boolean; login?: string; text_only?: boolean;
  reasons?: Record<"chat" | "team" | "browser", string>;
};

export function providerReason(reason: string | undefined, zh: boolean) {
  if (reason?.startsWith("missing_env:")) {
    const key = reason.slice("missing_env:".length);
    return zh ? `缺少环境变量 ${key}` : `Missing environment variable ${key}`;
  }
  switch (reason) {
    case "workspace_credential_unavailable": return zh ? "工作区推理凭据不可用" : "Workspace credential unavailable";
    case "credential_command_unavailable": return zh ? "凭据命令不可用" : "Credential command unavailable";
    case "invalid_provider_env_key": return zh ? "凭据变量名无效" : "Invalid credential variable";
    case "login_required": return zh ? "需要登录" : "Sign in required";
    case "missing_cli": return zh ? "未找到 CLI" : "CLI missing";
    case "unsupported_permissions": return zh ? "不支持此权限" : "Unsupported permissions";
    default: return zh ? "不可用" : "Unavailable";
  }
}

export function useProviders(project: string, scope: string, enabled = true) {
  return useProviderCheck(project, scope, enabled)?.providers;
}

export function useProviderCheck(project: string, scope: string, enabled: boolean, revision = 0) {
  const [snapshot, set] = useState<{scope: string; revision: number; providers?: Backend[]; projectBackend?: string}>();
  useEffect(() => {
    if (!enabled || !project) return;
    const controller = new AbortController();
    void mbFetch<{providers: Backend[]; default_backend?: string}>(project, "/providers", {signal: controller.signal})
      .then(({providers, default_backend}) => {
        if (controller.signal.aborted) return;
        const valid = Array.isArray(providers) && providers.every(p =>
          p && typeof p.id === "string" && typeof p.available === "boolean");
        set({scope, revision, providers: valid ? providers : undefined, projectBackend: default_backend});
      }).catch(() => { if (!controller.signal.aborted) set({scope, revision}); });
    return () => controller.abort();
  }, [project, scope, enabled, revision]);
  return snapshot?.scope === scope ? snapshot : undefined;
}

export function optionsFor(rows: Backend[] | undefined, surface: "team" | "browser") {
  return MAIN_BOT_PROVIDERS.flatMap(p => {
    const row = rows?.find(r => r.id === p.id);
    if (!row?.reasons || row.reasons[surface] === "unsupported_permissions") return [];
    return [{...p, reason: row.reasons[surface], login: row.login}];
  });
}

export function ProviderOptions({options}: {options: ReturnType<typeof optionsFor>}) {
  const zh = useUiPreferences().language === "zh-CN";
  return <>
    {!options.some(p => !p.reason) && <option value="" disabled>{zh ? "暂无可用工具" : "No available provider"}</option>}
    {options.map(p => <option key={p.id} value={p.id} disabled={!!p.reason}>
      {p.label}{p.reason ? " · " + providerReason(p.reason, zh) :
        p.login === "unknown" ? (zh ? " · 登录未核实" : " · Login unverified") : ""}
    </option>)}
  </>;
}
