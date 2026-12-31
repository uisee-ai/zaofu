import { useId, useState } from "react";
import { CheckCircle2, ChevronDown, CircleDashed, RefreshCw, Terminal } from "lucide-react";
import { getOnboarding } from "../../api/client";
import type { OnboardingBackend, OnboardingStatus } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import { assistantName } from "./projectEntryText";
import { validAssistants, type AssistantSelection } from "./assistantSelection";

interface Props {
  context: "welcome" | "project";
  rows: OnboardingBackend[];
  value: AssistantSelection;
  disabled: boolean;
  onChange: (value: AssistantSelection) => void;
  onRefresh: (status: OnboardingStatus) => void;
}

export function AssistantPicker({ context, rows, value, disabled, onChange, onRefresh }: Props) {
  const { text, t } = useUiPreferences();
  const id = useId();
  const [checking, check] = useState(false);
  const [failed, fail] = useState(false);
  const { backend, verifyBackend, mixedEnabled } = value;
  const current = rows.find(item => item.id === backend);
  const detected = rows.filter(item => item.detected);
  const others = detected.filter(item => item.id !== backend);
  const canMix = Boolean(current?.detected && others.length);
  const status = current?.detected ? text("settings.available") : text("settings.missing");
  const Indicator = current?.detected ? CheckCircle2 : CircleDashed;

  async function refresh() {
    check(true);
    fail(false);
    try {
      const fresh = await getOnboarding();
      onRefresh(fresh);
    } catch {
      fail(true);
    } finally {
      check(false);
    }
  }

  function choose(primary: string, mixed: boolean) {
    const options = detected.filter(item => item.id !== primary);
    const preferred = primary === "codex" ? "claude-code" : "codex";
    const verifier = mixed && detected.some(row => row.id === primary)
      ? options.find(row => row.id === verifyBackend || (verifyBackend === primary && row.id === backend))
        ?? options.find(row => row.id === preferred) ?? options[0]
      : undefined;
    onChange({ backend: primary, mixedEnabled: Boolean(verifier), verifyBackend: verifier?.id || "" });
  }

  function option(item: OnboardingBackend) {
    return <option key={item.id} value={item.id}>{assistantName(item.id, rows)}</option>;
  }

  return (
    <fieldset className="assistant-picker" disabled={disabled || checking} aria-busy={checking}>
      <div className="assistant-heading">
        <label htmlFor={id}>{t("Primary provider")}</label>
        <span role="status">{text("assistant.found")} {detected.length}/{rows.length}</span>
        <button type="button" onClick={refresh}>
          <RefreshCw size={13} aria-hidden />{text(checking ? "settings.checking" : "settings.recheck")}
        </button>
      </div>
      {failed && <div role="alert">{text("settings.fetchError")}</div>}
      <div className="assistant-select">
        <Terminal size={17} aria-hidden />
        <select id={id} data-testid={context + "-assistant"} value={backend}
          aria-describedby={id + "-hint"} onChange={e => choose(e.target.value, mixedEnabled)}>
          {!current && <option value="" disabled>{text("assistant.choose")}</option>}
          {detected.length > 0 && <optgroup label={text("settings.available")}>{detected.map(option)}</optgroup>}
          {detected.length < rows.length && (
            <optgroup label={text("settings.missing")}>{rows.filter(item => !item.detected).map(option)}</optgroup>
          )}
        </select>
        <ChevronDown size={16} aria-hidden />
      </div>
      <div className="assistant-detail" id={id + "-hint"}>
        {current && <div className="assistant-status" data-found={current.detected}>
          <Indicator aria-hidden size={14} />{status}
          <code>{current.path || current.commands?.join(" / ") || current.id}</code>
        </div>}
        <span>{text(current?.detected ? "assistant.scope" : "assistant.missing")}</span>
      </div>
      <div className="assistant-team">
        <label>
          <input type="checkbox" data-testid={context + "-mixed-enabled"} checked={mixedEnabled}
            disabled={!canMix && !mixedEnabled} onChange={e => choose(backend, e.target.checked)} />
          <span><strong>{t("Mixed team")}</strong>
            <small>{canMix ? t("Use a different coding assistant to verify results independently.") : text("assistant.two")}</small>
          </span>
        </label>
        {mixedEnabled && <>
          <label htmlFor={id + "-verify"}>{text("assistant.verifier")}</label>
          <div className="assistant-select">
            <CheckCircle2 size={16} aria-hidden />
            <select id={id + "-verify"} data-testid={context + "-verify"} value={verifyBackend}
              onChange={e => onChange({ backend, mixedEnabled, verifyBackend: e.target.value })}>
              {!others.some(row => row.id === verifyBackend) &&
                <option value={verifyBackend} disabled>{assistantName(verifyBackend, rows) || text("assistant.choose")}</option>}
              {others.map(option)}
            </select>
            <ChevronDown size={16} aria-hidden />
          </div>
          {!validAssistants(value, rows) && <div role="alert">{text("assistant.stale")}</div>}
        </>}
      </div>
    </fieldset>
  );
}
