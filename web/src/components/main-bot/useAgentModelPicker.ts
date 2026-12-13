import { useEffect, useState } from "react";
import { mbFetch, getMainBotModelCatalog, type MainBotModelCatalog, type MainBotModelOption } from "../../api/mainBotClient";
import { MAIN_BOT_PROVIDERS, normalizeProviderId, type MainBotProviderId } from "./types";

type Backend = { id: string; available: boolean };
type Catalogs = Partial<Record<MainBotProviderId, MainBotModelCatalog | null>>;
type Choice = { provider: MainBotProviderId; model: string; effort: string };

export function modelEffort(model: MainBotModelOption, preferred?: string | null) {
  return [preferred, model.default_effort].find((value) => value && model.efforts.includes(value)) || model.efforts[0] || "";
}

export function useAgentModelPicker(
  project: string, thread: string, latestBackend: string | undefined,
  backends?: Backend[],
) {
  const scope = JSON.stringify([project, thread]);
  const [open, setOpen] = useState(false);
  const [choice, setChoice] = useState<(Choice & { scope: string }) | null>(null);
  const [loaded, setLoaded] = useState<{ scope: string; catalogs: Catalogs }>({ scope: "", catalogs: {} });
  const [detection, setDetection] = useState<{ scope: string; providers: Backend[] } | null>(null);
  // The settings page can recheck commands in a separate tab. Refresh on open
  // and keep the server snapshot as fallback for older installations.
  useEffect(() => {
    if (!open || !project) return;
    const controller = new AbortController();
    void mbFetch<{ providers: Backend[] }>(project, "/providers", { signal: controller.signal })
      .then(({ providers }) => {
        if (!controller.signal.aborted && Array.isArray(providers) && providers.length
            && providers.every(p => p && typeof p.id === "string" && typeof p.available === "boolean")) {
          setDetection({ scope, providers });
        }
      }).catch(() => {
        if (!controller.signal.aborted) setDetection(null);
      });
    return () => controller.abort();
  }, [open, project, scope]);
  const detected = detection?.scope === scope ? detection.providers : backends;
  const lastProvider = normalizeProviderId(latestBackend);
  const agents = MAIN_BOT_PROVIDERS.filter(({ id }) => detected
    ? detected.some((backend) => backend.id === id && backend.available)
    : id === "codex-headless" || id === "antigravity-headless" || id === lastProvider);
  const manual = choice?.scope === scope && agents.some((agent) => agent.id === choice.provider) ? choice : null;
  const preferred = manual?.provider ?? lastProvider;
  const provider = agents.find((a) => a.id === preferred)?.id ?? agents[0]?.id ?? preferred;
  const catalogs = loaded.scope === scope ? loaded.catalogs : {};
  const catalog = agents.length ? catalogs[provider] : undefined;
  const model = catalog?.models.find((item) => item.model === (manual?.model || catalog.session_defaults?.model))
    ?? catalog?.models.find((item) => item.default) ?? catalog?.models[0];
  const defaults = catalog?.session_defaults;
  const preferredEffort = manual?.effort ?? (defaults?.model === model?.model ? defaults?.effort : null);
  const effort = model ? modelEffort(model, preferredEffort) : "";
  const wanted = (open ? agents.map((a) => a.id) : agents.filter((a) => a.id === provider).map((a) => a.id)).join(",");

  useEffect(() => { setOpen(false); }, [scope]);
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
    agents, catalogs, provider, model, effort, open, setOpen, project,
    unavailable: detected ? MAIN_BOT_PROVIDERS.filter(({ id }) => !agents.some(a => a.id === id)) : [],
    select: (next: Choice) => setChoice({ ...next, scope }),
  };
}

export type AgentModelPickerState = ReturnType<typeof useAgentModelPicker>;
