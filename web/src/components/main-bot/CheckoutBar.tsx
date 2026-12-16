import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Folder, GitBranch, HardDrive } from "lucide-react";
import { getChatCheckouts, selectChatBranch, type ChatCheckoutCatalog } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import type { ServiceBinding } from "../../api/mainBotServiceClient";
import { GitControl } from "../integrations/Repositories";
import { CheckoutService } from "./CheckoutService";

function savedCheckout(key: string) {
  try { return localStorage.getItem(key) || ""; } catch { return ""; }
}

export function useChatCheckout(project: string, thread: string) {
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
      const next = await getChatCheckouts(project);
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
  }, [key, project]);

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

function Selector({ icon, label, text, title, disabled, value, options, onChange }: {
  icon: ReactNode; label: string; text: string; title?: string; disabled: boolean;
  value: string; options: ReactNode; onChange: (value: string) => void;
}) {
  return <label className="mb-checkout-select" title={title || label}>
    {icon}<span>{text}</span>
    <select aria-label={label} disabled={disabled} value={value} onChange={(e) => onChange(e.target.value)}>{options}</select>
  </label>;
}

export function CheckoutBar({ state, disabled }: { state: ChatCheckoutState; disabled: boolean }) {
  const { t } = useUiPreferences();
  const { catalog, selected, busy, error } = state;
  const [newBranch, setNewBranch] = useState<string | null>(null);
  const locked = disabled || busy;
  const detached = selected?.head ? `HEAD · ${selected.head.slice(0, 8)}` : "HEAD";
  return <div className="mb-checkout-bar" aria-label={t("Git workspace")} role="group">
    {catalog?.host && <span className="mb-checkout-host"><HardDrive size={13} />{catalog.host}</span>}
    {!!catalog?.worktrees.length && <>
      <Selector icon={<Folder size={14} />} label={t("Worktree")} title={selected?.path}
        text={selected ? `${selected.name} · ${t("Worktree")}` : t("Select worktree")} disabled={locked}
        value={selected?.id || ""} onChange={(id) => { setNewBranch(null); state.choose(id); }}
        options={<>{!selected && <option value="">{t("Select worktree")}</option>}
          {catalog.worktrees.map((wt) => <option key={wt.id} value={wt.id}>{wt.path} · {wt.branch || wt.head.slice(0, 8)}</option>)}</>} />
      <Selector icon={<GitBranch size={14} />} label={t("Branch")} text={selected?.branch || (selected ? detached : "—")}
        disabled={locked || !selected} value={selected?.branch || ""} onChange={(name) => {
          if (name === ":new") setNewBranch("");
          else { setNewBranch(null); void state.branch(name); }
        }} options={<>
          {!selected?.branch && <option value="">{detached}</option>}
          {[...new Set([...catalog.branches, ...(selected?.branch ? [selected.branch] : [])])].map((name) =>
            <option key={name} value={name}>{name}</option>)}
          <option value=":new">{t("New branch and worktree…")}</option>
        </>} />
      {selected && <GitControl key={state.project + selected.id} project={state.project}
        checkout={selected.id} disabled={locked} updated={() => void state.refresh()} />}
      {selected && <CheckoutService key={selected.id} project={state.project} thread={state.thread} checkout={selected.id}
        branch={selected.branch || detached} disabled={locked} onOpen={state.setOpenedService} />}
    </>}
    {catalog && !catalog.worktrees.length && <span>{t("No Git worktrees")}</span>}
    {newBranch !== null && selected && <form className="mb-branch-form" onSubmit={async (e) => {
      e.preventDefault();
      if (newBranch && await state.branch(newBranch, true)) setNewBranch(null);
    }}>
      <label>{t("New branch from")} {selected.branch || detached}
        <input autoFocus required aria-label={t("New branch name")} value={newBranch} disabled={locked}
          onChange={(e) => setNewBranch(e.target.value)} /></label>
      <button type="submit" disabled={locked || !newBranch.trim()}>{t("Create and select")}</button>
      <button type="button" disabled={busy} onClick={() => setNewBranch(null)}>{t("Cancel")}</button>
    </form>}
    {(!catalog || busy) && !error && <small role="status">{t(busy ? "Preparing worktree…" : "Reading Git…")}</small>}
    {error && <small role="alert">{error} <button type="button" onClick={() => void state.refresh()}>{t("Refresh")}</button></small>}
  </div>;
}
