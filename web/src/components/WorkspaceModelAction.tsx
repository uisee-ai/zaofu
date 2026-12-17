import { useEffect, useState } from "react";
import { getKanbanModelCatalog, KanbanModelCatalogError, type KanbanModelCatalog } from "../api/client";

interface Props {
  projectId: string;
  provider: string;
  surface: "terminal" | "channel";
  label: string;
  current?: string;
  disabled?: boolean;
  onApply: (model: string) => void;
}

export function WorkspaceModelAction({ projectId, provider, surface, label, current = "", disabled, onApply }: Props) {
  const client = ({ "claude-headless": "claude-code", claude: "claude-code", "codex-headless": "codex" } as Record<string, string>)[provider] || provider;
  const [catalog, setCatalog] = useState<KanbanModelCatalog | null>(null);
  const [choice, setChoice] = useState(current);
  const [failure, setFailure] = useState("");
  const [legacy, setLegacy] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setCatalog(null); setFailure(""); setLegacy(false); setChoice(current);
    if (client !== "codex" && client !== "claude-code") { setLegacy(true); return; }
    void getKanbanModelCatalog(projectId, "", "", controller.signal, client === "claude-code" ? "claude-headless" : "codex-headless", surface, client).then((data) => {
      if (!controller.signal.aborted) setCatalog(data);
    }).catch((err: unknown) => {
      if (controller.signal.aborted) return;
      if (err instanceof KanbanModelCatalogError && err.status === 404) setLegacy(true);
      else setFailure(err instanceof Error ? err.message + (err instanceof KanbanModelCatalogError && err.lastSuccess ? " · " + err.lastSuccess : "") : "Model catalog unavailable");
    });
    return () => controller.abort();
  }, [projectId, client, current, surface, revision]);
  if (legacy) return surface === "terminal" ? <button type="button" role="menuitem" disabled={disabled} onClick={() => onApply("")}>{label}</button> : null;
  if (failure) return <div role="status">{provider} · {failure} <button type="button" onClick={() => setRevision(n => n + 1)}>Retry</button></div>;
  if (!catalog) return <span role="status">Loading {provider} models…</span>;
  const fallback = catalog.session_defaults?.model || "";
  const available = catalog.models.some(item => item.model === (choice || fallback));
  return <div>
    <label>{provider} model <select aria-label={provider + " model"} value={choice} disabled={disabled} onChange={event => setChoice(event.target.value)}>
      <option value="">Default · {fallback}</option>
      {choice && !catalog.models.some(item => item.model === choice) && <option value={choice} disabled>{choice} · unavailable</option>}
      {catalog.models.map(item => <option key={item.model} value={item.model}>{item.label}</option>)}
    </select></label>
    {!available && <small role="status">Selected model unavailable</small>}
    <button type="button" disabled={disabled || !available || (surface === "channel" && choice === current)} onClick={() => onApply(choice)}>{label}</button>
  </div>;
}
