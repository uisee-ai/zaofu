import { useState } from "react";
import { FileCode2, LoaderCircle, ShieldCheck } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import { FileDecisionActions } from "./ProjectWriteApproval";
import { changedLines, projectEditInput } from "./projectEdit";
import "./ProjectEditApproval.css";

export default function ProjectEditApproval({ request, workspace, backend, busy, error, onDecision }: {
  request: Record<string, unknown>;
  workspace: string;
  backend: string;
  busy: boolean;
  error: string;
  onDecision: (decision: "allow_once" | "decline", words?: string) => Promise<void>;
}) {
  const { t } = useUiPreferences();
  const [declining, setDeclining] = useState(false);
  const [showSpaces, setShowSpaces] = useState(false);
  const input = projectEditInput(request);
  const submit = (decline: boolean, words?: string) => {
    if (busy || (!decline && !input)) return;
    setDeclining(decline);
    void onDecision(decline ? "decline" : "allow_once", words);
  };
  return (
    <div className="mb-write" data-testid="mb-project-edit" aria-busy={busy}>
      <div className="mb-write-head">
        <FileCode2 size={18} aria-hidden="true" />
        <strong>{t("Apply this change to the project?")}</strong>
        <span role="status">
          {busy ? <><LoaderCircle className="mb-spin" size={15} aria-hidden="true" />
            {declining ? t("Submitting decline…") : t("Submitting approval…")}</>
            : <><ShieldCheck size={15} aria-hidden="true" />{t("Only the change shown, once")}</>}
        </span>
      </div>
      {!input ? <div role="alert">{t("Cannot verify this change. Decline and ask for a new proposal.")}</div> : <>
        <div className="mb-edit-preview">
          <div className="mb-write-name">
            <span>{t("Project")} <bdi>{workspace}</bdi></span>
            <strong className="mono"><bdi>{input.path}</bdi></strong>
            <label>
              <input type="checkbox" checked={showSpaces} onChange={event => setShowSpaces(event.target.checked)} />
              {t("Show whitespace")}
            </label>
          </div>
          <div className="mb-edit-diff mono" dir="ltr" role="region" aria-label={t("Compare changes")} tabIndex={0}>
            {(["before", "after"] as const).map(side => input[side] && (
              <div key={side} data-side={side} role="group" aria-label={side === "before" ? t("Removed lines") : t("Added lines")}>
                {changedLines(input[side], input.start_line).map(line => (
                  <div key={line.number} className="mb-edit-line">
                    <span>{line.number}</span><b aria-hidden="true">{side === "before" ? "−" : "+"}</b>
                    <code>{showSpaces ? line.content.replaceAll(" ", "·").replaceAll("\u3000", "⟦U+3000⟧").replaceAll("\t", "→\t") : line.content}</code>
                    <small>{line.ending || t("No final newline")}</small>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </div>
        <details className="mb-edit-versions">
          <summary>{t("File versions")} · <span className="mono">{input.before_sha256.slice(0, 10)} → {input.sha256.slice(0, 10)}</span></summary>
          <div>{[backend, "project_edit"].filter(Boolean).join(" · ")}</div>
          <div>{t("Original file")} · SHA-256 <span className="mono">{input.before_sha256}</span></div>
          <div>{t("Proposed file")} · SHA-256 <span className="mono">{input.sha256}</span></div>
        </details>
      </>}
      {error && <div role="alert">{t("Could not submit your decision. Check that the request is still current.")} {error}</div>}
      <FileDecisionActions busy={busy} canApprove={!!input} label={t("Apply once")} submit={submit} />
    </div>
  );
}
