import { prepareFirstDraft } from "../main-bot/firstDraft";
import { useState } from "react";
import { ArrowRight, FolderOpen, Settings2, ShieldCheck } from "lucide-react";
import { getOnboarding, initWorkspaceProject, validateWorkspaceProjectPath } from "../../api/client";
import type { OnboardingStatus } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import { resolveWorkspaceProjectPath } from "../../app/workspaceProjectSelection";
import { assistantName, projectEntryText } from "./projectEntryText";
import "./CloudStart.css";

export function canStartCloudProject(mode: string | undefined, status: OnboardingStatus) {
  return mode === "controller_session" && !!status.private_project_root && status.cloud_start?.ready === true
    && status.backends.some(row => row.detected && row.id === status.cloud_start?.assistant)
    && status.preflight.length > 0 && status.preflight.every(item => item.ok || item.optional);
}

export function CloudCheckFailed({ status, retry }: {
  status: OnboardingStatus; retry: (result: OnboardingStatus) => void;
}) {
  const { t } = useUiPreferences();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  async function recheck() {
    setBusy(true);
    try {
      const result = await getOnboarding();
      setFailed(false);
      retry(result);
    } catch { setFailed(true); }
    finally { setBusy(false); }
  }
  return <section className="cloud-start" data-testid="cloud-check-failed">
    <h2>{t("Cloud workspace checks need attention")}</h2>
    <p>{t("Ask your administrator to check the runtime image. Checks can take a minute to refresh.")}</p>
    <ul>{status.preflight.filter(check => !check.ok && !check.optional).map(check =>
      <li key={check.name}>{check.name} · {t("Missing")}</li>)}</ul>
    {failed && <p role="alert">{t("Could not load setup status.")}</p>}
    <button type="button" className="primary-action" disabled={busy} onClick={() => void recheck()}>
      {t(busy ? "Checking environment…" : "Retry")}
    </button>
  </section>;
}

export function CloudStart({ status, onAdvanced, onSettings, onCreated }: {
  status: OnboardingStatus;
  onAdvanced: () => void;
  onSettings: () => void;
  onCreated: (projectId: string, result: Record<string, unknown>) => void;
}) {
  const { t } = useUiPreferences();
  const [name, setName] = useState("");
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const backend = status.cloud_start!.assistant;
  const unavailable = status.preflight.some(item => item.name === "Codex sandbox" && !item.ok);
  async function create() {
    if (busy) return;
    const folder = name.trim();
    if (!folder || folder.startsWith(".") || /[\\/\p{C}]/u.test(folder) || folder.startsWith("~")) {
      setError(t("Enter a project name, without a folder path."));
      return;
    }
    const root = resolveWorkspaceProjectPath(folder, status.private_project_root);
    setBusy(true);
    setError("");
    try {
      const inspection = await validateWorkspaceProjectPath(root);
      if (inspection.admission.action !== "initialize_project" || inspection.root_exists ||
          inspection.root_resolved !== root) {
        setError(t("Choose a new name or open the existing project in advanced settings."));
        return;
      }
      const result = await initWorkspaceProject({
        root, create_only: true, name: folder, workspace: "default", backend, mixed_enabled: status.mixed_enabled,
        verify_backend: status.verify_backend || undefined,
      });
      if (result.status === "path_taken" || result.status === "already_initialized") {
        setError(t("Choose a new name or open the existing project in advanced settings."));
        return;
      }
      const id = (result.project as {project_id?: string} | undefined)?.project_id;
      if (!id || result.ok === false) throw new Error(String(result.reason || "project action failed"));
      if (draft.trim()) prepareFirstDraft(id, draft);
      onCreated(id, result);
    } catch (err) {
      setError(projectEntryText(err instanceof Error ? err.message : "project action failed", t));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="cloud-start" data-testid="cloud-start">
      <div className="cloud-start-ready"><ShieldCheck size={17} />{t("Cloud workspace ready")} · {assistantName(backend, status.backends)}</div>
      <h2>{t("What would you like to build?")}</h2>
      {status.cloud_start?.reviewed_files && <p>{t("The assistant will ask before writing each file.")}
        {unavailable && " " + t("Direct terminal commands are unavailable.")}</p>}
      <form onSubmit={event => { event.preventDefault(); void create(); }}>
        <label>{t("Project name")}
          <input required maxLength={80} disabled={busy} value={name} placeholder="duck-hop"
            onChange={event => { setError(""); setName(event.target.value); }} />
        </label>
        <label>{t("First message (optional)")}
          <textarea rows={3} disabled={busy} value={draft} placeholder={t("Describe your idea. Review it in chat before sending.")}
            onChange={event => setDraft(event.target.value)} />
        </label>
        {error && <div role="alert">{error}</div>}
        <button className="primary-action" type="submit" disabled={busy || !name.trim()}>
          {busy ? t("Creating project…") : t("Create project and open chat")} <ArrowRight size={16} />
        </button>
      </form>
      <div className="cloud-start-links">
        <button type="button" disabled={busy} onClick={onAdvanced}><FolderOpen size={16} />{t("Open existing project or advanced settings")}</button>
        <button type="button" disabled={busy} onClick={onSettings}><Settings2 size={16} />{t("Assistant settings")}</button>
      </div>
    </section>
  );
}
