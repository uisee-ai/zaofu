import { useCallback, useEffect, useState } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import { getMainBotModelCatalog, type MainBotModelCatalog, type MainBotModelOption } from "../../api/mainBotClient";
import { MAIN_BOT_PROVIDERS, normalizeProviderId, providerLabel, type MainBotProviderId, type PermissionTier } from "./types";

import { providerReason, useProviderCheck } from "./ProviderOptions";
type Catalogs = Partial<Record<MainBotProviderId, MainBotModelCatalog | null>>;
type Choice = { provider: MainBotProviderId; model: string; effort: string };

function readChoice(key: string): Choice | undefined {
  try {
    const value = JSON.parse(localStorage.getItem(key) || "null");
    if (MAIN_BOT_PROVIDERS.some(p => p.id === value?.provider)
      && typeof value.model === "string" && typeof value.effort === "string") return value;
  } catch { /* Use session defaults when storage is unavailable. */ }
}

function remember(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* Private mode can reject storage. */ }
}

export function rememberForkSettings(project: string, thread: string, choice: Choice, tier: PermissionTier) {
  const scope = JSON.stringify([project, thread]);
  remember("zf.chat.model.v1:" + scope, JSON.stringify(choice));
  // Never propagate Full Access to a newly created thread.
  remember("zf.chat.mode.v1:" + scope, tier === "plan" || tier === "text" ? tier : "ask");
}

export function useThreadPermission(project: string, thread: string) {
  const key = "zf.chat.mode.v1:" + JSON.stringify([project, thread]);
  const [mode, set] = useState<{key:string; tier:PermissionTier}>();
  let tier: PermissionTier = "ask";
  try {
    const stored = localStorage.getItem(key);
    if (stored === "plan" || stored === "text") tier = stored;
  } catch { /* Use Ask. */ }
  // A privileged selection is ephemeral and must never follow a switch or reload.
  useEffect(() => { set(prev => prev?.key === key ? prev : undefined); }, [key]);
  return [mode?.key === key ? mode.tier : tier, (next: PermissionTier) => {
    remember(key, next === "plan" || next === "text" ? next : "ask");
    set({key, tier:next});
  }] as const;
}

export function modelEffort(model: MainBotModelOption, preferred?: string | null) {
  return [preferred, model.default_effort].find((value) => value && model.efforts.includes(value)) || model.efforts[0] || "";
}

export function useAgentModelPicker(project: string, thread: string, defaults: { thread?: string; workspace?: string }) {
  const { text, language } = useUiPreferences();
  const scope = JSON.stringify([project, thread]);
  const [entry, show] = useState<"model" | "permissions" | null>(null);
  const open = entry !== null;
  const [revision, refresh] = useState(0);
  const recheck = useCallback(() => refresh(value => value + 1), []);
  const setEntry = useCallback((next: typeof entry) => {
    if (next) recheck();
    show(next);
  }, [recheck]);
  const [choice, setChoice] = useState<(Choice & { scope: string }) | null>(null);
  const [loaded, setLoaded] = useState<{ scope: string; catalogs: Catalogs }>({ scope: "", catalogs: {} });
  const check = useProviderCheck(project, scope, true, revision);
  const detected = check?.providers;
  const agents = MAIN_BOT_PROVIDERS.filter(({ id }) => detected?.some(row => row.id === id && row.available));
  const key = "zf.chat.model.v1:" + scope;
  const manual = choice?.scope === scope ? choice : readChoice(key);
  // Availability controls dispatch, never the user's destination.
  const provider = manual?.provider ?? normalizeProviderId(defaults.thread || check?.projectBackend || defaults.workspace);
  const label = providerLabel(provider);
  const reasonFor = (id: MainBotProviderId) => {
    if (!check) return text("settings.checking");
    if (!detected) return text("settings.fetchError");
    const row = detected.find(item => item.id === id);
    return row?.available ? "" : providerReason(row?.reasons?.chat || row?.login, language === "zh-CN");
  };
  const reason = reasonFor(provider);
  const blocked = reason && label + " · " + reason;
  const catalogs = loaded.scope === scope ? loaded.catalogs : {};
  const catalog = blocked ? undefined : catalogs[provider];
  const sessionDefaults = catalog?.session_defaults;
  // A local Codex default can be absent from model/list. Keep it without changing the advertised choices.
  const configured = provider === "codex-headless" && sessionDefaults?.source === "provider_config"
    && sessionDefaults.model && !manual?.model ? sessionDefaults.model : undefined;
  const model = catalog?.models.find((item) => item.model === (manual?.model || sessionDefaults?.model))
    ?? (configured ? {
      model: configured, label: configured, default: true,
      default_effort: sessionDefaults?.effort || "", efforts: sessionDefaults?.effort ? [sessionDefaults.effort] : [],
    } : undefined)
    ?? catalog?.models.find((item) => item.default) ?? catalog?.models[0];
  const effortKey = (agent: string, name: string) =>
    "zf.chat.effort.v1:" + JSON.stringify([project, thread, agent, name]);
  function storedEffort(agent: MainBotProviderId, name: string) {
    if (manual?.provider === agent && manual.model === name) return manual.effort;
    try { return localStorage.getItem(effortKey(agent, name)); } catch { return null; }
  }
  const preferredEffort = model && (storedEffort(provider, model.model)
    ?? (sessionDefaults?.model === model.model ? sessionDefaults.effort : null));
  const effort = model ? modelEffort(model, preferredEffort) : "";
  const wanted = (open ? agents.map((a) => a.id) : agents.filter((a) => a.id === provider).map((a) => a.id)).join(",");

  useEffect(() => { show(null); }, [scope]);
  useEffect(() => {
    if (!project || !wanted) return;
    const controller = new AbortController();
    const publish = (id: MainBotProviderId, result: MainBotModelCatalog | null) => {
      if (controller.signal.aborted) return;
      setLoaded((prev) => ({ scope, catalogs: { ...(prev.scope === scope ? prev.catalogs : {}), [id]: result } }));
    };
    for (const id of wanted.split(",") as MainBotProviderId[]) {
      // A completed catalogue belongs to this project and thread. Retry failed reads on reopen.
      if (loaded.scope === scope && loaded.catalogs[id]) continue;
      void getMainBotModelCatalog(project, id, thread, false, controller.signal)
        .then((result) => publish(id, result.backend === id && Array.isArray(result.models) ? result : null), () => publish(id, null));
    }
    return () => controller.abort();
    // Changes to completed reads must not abort sibling requests.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project, thread, scope, wanted, open]);

  return {
    agents, catalogs, provider, label, model, effort, open, entry, setEntry, project, blocked, reasonFor, recheck,
    checking: check?.revision !== revision, detected,
    supportsText: detected?.some(row => row.id === provider && row.available && row.text_only === true) === true,
    unavailableCount: detected ? MAIN_BOT_PROVIDERS.length - agents.length : 0,
    storedEffort,
    effortUnavailable: !!preferredEffort && preferredEffort !== effort,
    select: (next: Choice) => {
      if (reasonFor(next.provider)) return;
      // Preserve a previous v1 selection when the user switches away for the first time.
      for (const entry of [manual, next]) {
        if (entry?.model && entry.effort) remember(effortKey(entry.provider, entry.model), entry.effort);
      }
      remember(key, JSON.stringify(next));
      setChoice({ ...next, scope });
    },
  };
}

export type AgentModelPickerState = ReturnType<typeof useAgentModelPicker>;
