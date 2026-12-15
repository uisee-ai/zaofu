import { useEffect, useState } from "react";
import { CheckCircle2, CircleDashed, RefreshCw } from "lucide-react";
import { mbFetch } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { MAIN_BOT_PROVIDERS, type MainBotProviderId } from "../main-bot/types";

interface Detection {
  id: MainBotProviderId;
  available: boolean;
  login?: string;
  commands: string[];
  protocol: string;
  resume: boolean;
  models: boolean;
  usage: boolean;
}

export function ProviderSettings({ projectId }: { projectId: string }) {
  const { text, t } = useUiPreferences();
  const [revision, setRevision] = useState(0);
  const [rows, setRows] = useState<Detection[]>([]);
  const [phase, setPhase] = useState<"loading" | "ready" | "error">("loading");
  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    setPhase("loading");
    mbFetch<{ providers: Detection[] }>(projectId, "/providers", { signal: controller.signal }).then(result => {
      if (controller.signal.aborted) return;
      if (!Array.isArray(result.providers) || !result.providers.length) throw new Error("Missing provider list");
      setRows(result.providers);
      setPhase("ready");
    }).catch(() => { if (!controller.signal.aborted) setPhase("error"); });
    return () => controller.abort();
  }, [projectId, revision]);

  if (!projectId) return <p role="status">{text("settings.noProject")}</p>;
  return <div className="studio-providers">
    <p className="settings-description">{text("settings.detection")}</p>
    <button className="icon-button" type="button" disabled={phase === "loading"} onClick={() => setRevision(v => v + 1)}>
      <RefreshCw aria-hidden size={14} />{text(phase === "loading" ? "settings.checking" : "settings.recheck")}
    </button>
    {phase === "error" && <p role="alert">{text("settings.fetchError")}</p>}
    {phase === "ready" && <ul aria-label={text("settings.providers")}>
      {MAIN_BOT_PROVIDERS.map(provider => {
        const row = rows.find(item => item.id === provider.id);
        if (!row) return null;
        const needsLogin = row.login === "login_required";
        const Icon = row.available ? CheckCircle2 : CircleDashed;
        return <li key={row.id}>
          <div className="studio-provider-title"><strong>{provider.label}</strong>
            <span data-available={row.available}><Icon aria-hidden size={14} />{text(needsLogin ? "settings.signIn" : row.available ? "settings.available" : "settings.missing")}</span>
          </div>
          <code>{row.commands.join(" / ")}</code> · {row.protocol}
          {!row.available && !needsLogin && <p>{text("settings.checkPath")}</p>}
          <dl>{(["resume", "models", "usage"] as const).map(key => <div key={key}>
            <dt>{text(`settings.${key}`)}</dt><dd>{t(row[key] ? "Supported" : "Unsupported")}</dd>
          </div>)}</dl>
        </li>;
      })}
    </ul>}
    <p className="settings-footnote">{text("settings.experimental")}</p>
  </div>;
}
