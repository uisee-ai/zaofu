import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, Folder } from "lucide-react";
import { getChatCheckouts, selectChatBranch, type ChatCheckoutCatalog } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import type { ServiceBinding } from "../../api/mainBotServiceClient";
import { CheckoutMenu } from "./CheckoutMenu";

function savedCheckout(key: string) {
  try { return localStorage.getItem(key) || ""; } catch { return ""; }
}

export function useChatCheckout(project: string, thread: string, readCheckouts: () => Promise<ChatCheckoutCatalog>) {
  const key = `zf.chat.checkout.v1:${JSON.stringify([project, thread])}`;
  const revision = useRef(0);
  const selecting = useRef(false);
  const [data, setData] = useState<{ scope: string; catalog: ChatCheckoutCatalog; id: string }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const catalog = data?.scope === key ? data.catalog : undefined;
  const selected = catalog?.worktrees.find((item) => item.id === data?.id);
  const [opened, setOpened] = useState<{ scope: string; binding: ServiceBinding } | null>(null);
  const openedService = opened?.scope === key && opened.binding.checkout_id === selected?.id ? opened.binding : null;
  const setOpenedService = useCallback((binding: ServiceBinding | null) => {
    setOpened(binding ? { scope: key, binding } : null);
  }, [key]);

  const refresh = useCallback(async () => {
    if (selecting.current) return;
    const ticket = ++revision.current;
    try {
      const next = await readCheckouts();
      if (ticket !== revision.current) return;
      if (!Array.isArray(next.worktrees)) throw new Error("Git checkout information is unavailable.");
      setData((old) => ({
        scope: key, catalog: next,
        id: (old?.scope === key ? old.id : savedCheckout(key)) || next.default_id,
      }));
      setError("");
    } catch (err) {
      if (ticket === revision.current) setError(err instanceof Error ? err.message : "Git is unavailable.");
    }
  }, [key, readCheckouts]);

  useEffect(() => {
    selecting.current = false;
    setOpened(null);
    setBusy(false);
    setError("");
    void refresh();
    return () => { revision.current++; };
  }, [refresh]);

  useEffect(() => {
    const reload = () => void refresh();
    window.addEventListener("focus", reload);
    return () => window.removeEventListener("focus", reload);
  }, [refresh]);

  async function select(load: () => Promise<ChatCheckoutCatalog & { selected_id: string }>) {
    if (selecting.current) return false;
    selecting.current = true;
    const ticket = ++revision.current;
    setBusy(true);
    setError("");
    try {
      const next = await load();
      if (ticket !== revision.current) return false;
      if (!next.worktrees.some((item) => item.id === next.selected_id)) throw new Error("The worktree changed. Refresh and select again.");
      try { localStorage.setItem(key, next.selected_id); } catch { /* Still available in this tab. */ }
      setOpened(null);
      setData({ scope: key, catalog: next, id: next.selected_id });
      return true;
    } catch (err) {
      if (ticket === revision.current) setError(err instanceof Error ? err.message : "Could not select checkout.");
      return false;
    } finally {
      if (ticket === revision.current) {
        selecting.current = false;
        setBusy(false);
      }
    }
  }

  function choose(id: string) {
    return select(async () => ({ ...await getChatCheckouts(project, id), selected_id: id }));
  }

  function branch(name: string, create = false) {
    if (!selected) return Promise.resolve(false);
    const existing = catalog?.worktrees.find((item) => item.branch === name);
    if (existing && !create) return choose(existing.id);
    return select(() => selectChatBranch(project, selected.id, name, create));
  }

  return { project, thread, openedService, setOpenedService, catalog, selected, busy, error, choose, branch, refresh,
    ready: !busy && !!catalog && (!!selected || (!catalog.worktrees.length && !data?.id)) };
}

export type ChatCheckoutState = ReturnType<typeof useChatCheckout>;

export function CheckoutBar({ state, disabled, onOpenDiff }: {
  state: ChatCheckoutState; disabled: boolean; onOpenDiff: () => void;
}) {
  const { t } = useUiPreferences();
  const { catalog, selected, busy, error } = state;
  const locked = disabled || busy;
  const location = [catalog?.host, selected?.path].filter(Boolean).join(" · ");
  return <div className="mb-checkout-bar" aria-label={t("Git workspace")} role="group">
    {!!catalog?.worktrees.length && <>
      {catalog.worktrees.length === 1 && selected
        ? <span className="mb-checkout-folder" title={location}><Folder size={14} /><span>{selected.name}</span></span>
        : <label className="mb-checkout-select" title={location}>
            <Folder size={14} /><span>{selected?.name || t("Select worktree")}</span><ChevronDown size={12} />
            <select aria-label={t("Worktree")} disabled={locked} value={selected?.id || ""}
              onChange={e => void state.choose(e.target.value)}>
              {!selected && <option value="">{t("Select worktree")}</option>}
              {catalog.worktrees.map(wt => <option key={wt.id} value={wt.id}>
                {wt.path} · {wt.branch || wt.head.slice(0, 8)}
              </option>)}
            </select>
          </label>}
      {selected && <CheckoutMenu key={selected.id} state={state} disabled={locked} onOpenDiff={onOpenDiff} />}
    </>}
    {catalog && !catalog.worktrees.length && <span>{t("No Git worktrees")}</span>}
    {(!catalog || busy) && !error && <small role="status">{t(busy ? "Preparing worktree…" : "Reading Git…")}</small>}
    {error && <small role="alert">{error} <button type="button" onClick={() => void state.refresh()}>{t("Refresh")}</button></small>}
  </div>;
}
