import { useUiPreferences } from "../../app/UiPreferences";

export type AnalysisModel = { backend: string; model?: string; effort?: string };

export function analysisSettings({ backend, model, effort }: AnalysisModel) {
  return { backend, model, reasoning_effort: effort ?? "" };
}

export function canAnalyze({ backend, model }: AnalysisModel) {
  return !!model && (backend === "codex-headless" || backend === "claude-headless");
}

export function AnalysisNotice({ selection, error }: { selection: AnalysisModel; error: string }) {
  const { t } = useUiPreferences();
  const { backend, model, effort } = selection;
  const [reason, ...detail] = error.split(" · ");
  return <>
    <small data-testid="mb-analysis-model">
      {canAnalyze(selection) ? [backend, model, effort,
        t("Uses a read-only Agent and may incur model costs. No dispatch or changes.")].filter(Boolean).join(" · ")
        : t("Select a Codex or Claude model in chat to use read-only analysis.")}
    </small>
    {error && <p role="alert">{[t(reason), ...detail].join(" · ")}</p>}
  </>;
}
