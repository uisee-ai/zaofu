import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { Asterisk, Check, ChevronDown, CircleDashed, Orbit, Search, Shield, ShieldOff, SquareTerminal, Star, Waves } from "lucide-react";
import type { MainBotModelOption } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { MAIN_BOT_PROVIDERS, PERMISSION_TIERS, permissionDescription, type PermissionTier, providerLabel, type MainBotProviderId } from "./types";
import { modelEffort, type AgentModelPickerState } from "./useAgentModelPicker";
import "./agent-model-picker.css";

const icons = {
  "codex-headless": SquareTerminal, "antigravity-headless": Orbit, "claude-headless": Asterisk,
  "dsh-headless": Waves, "qoder-headless": CircleDashed,
};
const favoriteKey = "zf.agent.favoriteModels.v1";
const modelKey = (agent: string, model: string) => `${agent}/${model}`;
const effortNames: Record<string, string> = { minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra High", max: "Max", ultra: "Ultra" };

function readFavorites(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(favoriteKey) || "[]");
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
  } catch { return []; }
}

interface AgentModelPickerProps {
  picker: AgentModelPickerState;
  onModelEntry: () => void;
  permissionTier: PermissionTier;
  permissionBusy?: boolean;
  onPermissionTierChange: (tier: PermissionTier) => void;
}

export function AgentModelPicker({ picker, onModelEntry, permissionTier, permissionBusy, onPermissionTierChange }: AgentModelPickerProps) {
  const { t, text, language } = useUiPreferences();
  const { agents, catalogs, provider, model, effort, open, entry, setEntry, select } = picker;
  const [rail, setRail] = useState<MainBotProviderId | "favorites" | null>(null);
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [favorites, setFavorites] = useState(readFavorites);
  const [position, setPosition] = useState({ left: 0, bottom: 0, maxHeight: 360 });
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const permissions = useRef<HTMLSelectElement>(null);
  const activeTier = PERMISSION_TIERS.find((tier) => tier.id === permissionTier)!;
  const ShieldIcon = permissionTier === "full" ? ShieldOff : Shield;
  const dialogId = useId();
  const Icon = icons[provider];
  const close = () => { setEntry(null); trigger.current?.focus(); };

  useLayoutEffect(() => {
    if (!open) return;
    function place() {
      const anchor = trigger.current;
      if (!anchor) return;
      const r = anchor.getBoundingClientRect();
      const inset = 8;
      const width = panel.current?.offsetWidth ?? 0;
      setPosition({
        left: Math.max(inset, Math.min(r.right - width, window.innerWidth - width - inset)),
        bottom: window.innerHeight - r.top + 6,
        maxHeight: Math.min(360, Math.max(96, r.top - inset - 6)),
      });
    }
    place();
    setRail(null); setQuery(""); setExpanded(false);
    if (entry === "permissions") permissions.current?.focus();
    else if (search.current && !window.matchMedia("(pointer: coarse)").matches) search.current.focus();
    else panel.current?.focus();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); };
  }, [entry]);

  useEffect(() => {
    if (!open) return;
    const dismiss = (event: Event) => {
      const node = event.target;
      if (node instanceof Node && !panel.current?.contains(node) && !trigger.current?.contains(node)) setEntry(null);
    };
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("focusin", dismiss);
    return () => { document.removeEventListener("pointerdown", dismiss); document.removeEventListener("focusin", dismiss); };
  }, [open, setEntry]);

  const section = rail && (rail === "favorites" || agents.some((agent) => agent.id === rail)) ? rail : provider;
  const blocked = section === provider && picker.blocked;
  const selected = picker.detected?.find(row => row.id === provider);
  const signIn = (selected?.reasons?.chat || selected?.login) === "login_required";
  const rows = agents.flatMap((agent) => {
    if (section !== "favorites" && section !== agent.id) return [];
    return (catalogs[agent.id]?.models ?? []).filter((item) =>
      (section !== "favorites" || favorites.includes(modelKey(agent.id, item.model))) &&
      `${item.label} ${item.model}`.toLowerCase().includes(query.trim().toLowerCase()),
    ).map((item) => ({ agent: agent.id, item }));
  });
  const visible = expanded || query.trim() ? rows : rows.slice(0, 6);
  const focusModel = section === "favorites" || section === provider ? model : undefined;
  const loading = agents.some((a) => (section === "favorites" || section === a.id) && catalogs[a.id] === undefined);
  const choose = (agent: MainBotProviderId, item: MainBotModelOption) => {
    const saved = picker.storedEffort(agent, item.model);
    const nextEffort = saved || modelEffort(item, agent === provider && model?.model === item.model ? effort : undefined);
    select({ provider: agent, model: item.model, effort: nextEffort });
    if (item.efforts.length === 0) close();
  };
  const toggleFavorite = (key: string) => {
    const next = favorites.includes(key) ? favorites.filter((f) => f !== key) : [...favorites, key];
    setFavorites(next);
    try { localStorage.setItem(favoriteKey, JSON.stringify(next)); } catch { /* in-memory favorites remain usable */ }
  };
  function handleKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); return; }
    const shortcut = (event.ctrlKey || event.metaKey) && !event.altKey && /^[1-9]$/.test(event.key);
    if (shortcut) {
      const row = visible[Number(event.key) - 1];
      if (row) { event.preventDefault(); choose(row.agent, row.item); }
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      const options = Array.from(panel.current?.querySelectorAll<HTMLButtonElement>(".agent-picker-model") ?? []);
      if (!options.length || (event.target !== search.current && !options.includes(event.target as HTMLButtonElement))) return;
      event.preventDefault();
      const index = options.indexOf(document.activeElement as HTMLButtonElement);
      const step = event.key === "ArrowDown" ? 1 : -1;
      const current = index < 0 && step < 0 ? 0 : index;
      options[(current + step + options.length) % options.length].focus();
    }
  }
  return <>
    <button ref={trigger} type="button" className="agent-picker-trigger" aria-haspopup="dialog" aria-expanded={open}
      aria-controls={open ? dialogId : undefined} data-testid="agent-model-picker"
      aria-label={[t("Choose agent and model"), picker.blocked || picker.label, model?.label, effort].filter(Boolean).join(" · ")}
      title={picker.blocked || t("Choose agent and model")} onClick={() => {
        if (open) return close();
        onModelEntry();
        setEntry("model");
      }}>
      <Icon size={15} aria-hidden="true" /><span>{picker.blocked || model?.label || model?.model || picker.label}</span>
      {effort && <small>{t(effortNames[effort] || effort)}</small>}<ChevronDown size={13} aria-hidden="true" />
    </button>
    {open && createPortal(<div ref={panel} role="dialog" tabIndex={-1} aria-label={t("Choose agent and model")} id={dialogId}
      className="agent-picker-panel" style={position} onKeyDown={handleKey}>
      <div className="agent-picker-rail" role="group" aria-label={t("Agent")}>
        {[{ id: "favorites" as const, label: t("Favorites") }, ...MAIN_BOT_PROVIDERS].map(({ id, label }) => {
          const Glyph = id === "favorites" ? Star : icons[id];
          const reason = id === "favorites" ? "" : picker.reasonFor(id);
          const hint = reason ? label + " · " + reason : label;
          return <button key={id} type="button" disabled={!!reason} title={hint} aria-label={hint}
            aria-pressed={section === id} onClick={() => { setRail(id); setQuery(""); setExpanded(false); }}>
            <Glyph size={16} aria-hidden="true" />
            <span>{label}{reason && picker.detected && <small>{reason}</small>}</span>
          </button>;
        })}
      </div>
      {blocked ? <div className="agent-picker-blocked">
        <Icon size={24} aria-hidden="true" />
        <strong role="status">{blocked}</strong>
        {picker.detected && <p>{text(signIn ? "chat.signIn" : "chat.otherProvider")}</p>}
        <button type="button" disabled={picker.checking} onClick={() => { panel.current?.focus(); picker.recheck(); }}>
          {text(picker.checking ? "settings.checking" : "settings.recheck")}
        </button>
      </div> : <>
      <div className="agent-picker-center">
        <label className="agent-picker-search"><Search size={15} aria-hidden="true" />
          <input ref={search} value={query} onChange={(e) => setQuery(e.target.value)} aria-label={t("Search models")} placeholder={t("Search models")} />
        </label>
        <div className="agent-picker-list" role="group" aria-label={t("Models")}>
          {visible.map(({ agent, item }, index) => {
            const key = modelKey(agent, item.model), selected = agent === provider && model?.model === item.model;
            const Glyph = icons[agent];
            return <div key={key} className="agent-picker-row" data-selected={selected}>
              <button type="button" className="agent-picker-model" aria-pressed={selected}
                aria-label={`${providerLabel(agent)} · ${item.label || item.model}`} onClick={() => choose(agent, item)}>
                <Glyph size={14} /><span>{item.label || item.model}</span>{selected && <Check size={13} />}
              </button>
              <button type="button" className="agent-picker-star" title={t("Favorite model")} aria-label={`${t("Favorite model")} · ${item.label || item.model}`}
                aria-pressed={favorites.includes(key)} onClick={() => toggleFavorite(key)}><Star size={13} /></button>
              {index < 9 && <kbd>{/mac/i.test(navigator.platform) ? "⌘" : "Ctrl+"}{index + 1}</kbd>}
            </div>;
          })}
          {!visible.length && <p role="status">{t(loading ? "Loading models…" : section === "favorites" && !favorites.length ? "No favorite models" : "No models found")}</p>}
          {section !== "favorites" && !loading && !catalogs[section]?.models.length && agents.length > 0 &&
            <button className="agent-picker-more" type="button" onClick={() => { select({ provider: section, model: "", effort: "" }); close(); }}>{t("Use agent default")}</button>}
          {visible.length < rows.length && <button className="agent-picker-more" type="button" onClick={() => setExpanded(true)}>{t("Show more")}</button>}
        </div>
      </div>
      <div className="agent-picker-reasoning" role="group" aria-label={t("Reasoning")}>
        <div className="agent-picker-heading">{t("Reasoning")}</div>
        {focusModel && picker.effortUnavailable && <p role="status" data-testid="effort-fallback">
          {language === "zh-CN" ? "上次的推理强度不可用，已采用当前默认值。" : "Saved effort unavailable. Using the current default."}
        </p>}
        {focusModel?.efforts.length ? focusModel.efforts.map((level) =>
          <button type="button" key={level} aria-pressed={level === effort} onClick={() => {
            select({ provider, model: focusModel.model, effort: level }); close();
          }}>{t(effortNames[level] || level)}{level === effort && <Check size={14} />}</button>,
        ) : <p>{t(focusModel ? "Agent default" : "Select a model")}</p>}
      </div>
      </>}
      <div className="agent-picker-permissions">
        <div><small>{permissionTier === "text" && !picker.supportsText
          ? t("Text only is unavailable for this agent.") : t(permissionDescription(activeTier, provider))}</small>
          <a className="provider-link" target="_blank" rel="noopener noreferrer"
            href={`?project=${encodeURIComponent(picker.project)}&page=settings&settings=providers`}>
            {text("chat.manage")}{picker.unavailableCount ? ` · ${picker.unavailableCount} ${text("chat.unavailable")}` : ""} ↗
          </a>
        </div>
        <label><ShieldIcon size={14} /><select ref={permissions} data-testid="mb-permission-select"
          aria-label={t("Permissions")} disabled={permissionBusy} value={permissionTier} onChange={(event) => onPermissionTierChange(event.target.value as PermissionTier)}>
          {PERMISSION_TIERS.map((tier) => <option key={tier.id} value={tier.id}
            disabled={tier.id === "text" && !picker.supportsText}>{t(tier.label)}</option>)}
        </select></label>
      </div>
    </div>, document.body)}
  </>;
}
