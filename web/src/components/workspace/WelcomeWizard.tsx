// First-run host setup. Project admission starts after this wizard.
import { useState } from "react";

import { useUiPreferences } from "../../app/UiPreferences";
import { AssistantPicker } from "./AssistantPicker";
import { initialAssistants, validAssistants } from "./assistantSelection";
import { assistantName, projectEntryText } from "./projectEntryText";
import { getOnboarding, updateOnboarding } from "../../api/client";
import type { OnboardingStatus } from "../../api/types";

const TONE = {
  ok: "var(--ok)", warn: "var(--warn)", err: "var(--err)",
  text: "var(--text)", muted: "var(--muted-foreground, #667)",
  faint: "var(--text-tertiary, #889)", line: "var(--line)",
  brand: "var(--brand, #4477dd)", panel: "var(--panel)", bg: "var(--bg)",
};


interface Props {
  initialStatus: OnboardingStatus;
  review?: boolean;
  accessReady: boolean;
  onDone: () => void;
  passcodeMode: boolean;
  onUnlock: (passcode: string) => Promise<{ ok: boolean; reason?: string }>;
  onSaveToken: (token: string) => void;
  tokenPresent: boolean;
  sessionAuthorized: boolean;
  accountControls?: React.ReactNode;
}

export function WelcomeWizard({
  initialStatus, accessReady, review = false,
  onDone,
  onSaveToken, passcodeMode, onUnlock,
  tokenPresent,
  sessionAuthorized, accountControls,
}: Props) {
  const { t, text } = useUiPreferences();
  // Persist the original step numbers even when the session omits authorization.
  const steps = [
    { id: "backend", num: 1, title: t("Choose a coding assistant"), subtitle: t("Choose a coding assistant available in this environment.") },
    { id: "preflight", num: 2, title: t("Environment check"), subtitle: t("Check that the environment is ready.") },
    { id: "access", num: 3, title: t("Access"), subtitle: t("Authorize this browser to perform controlled actions.") },
    { id: "ready", num: 4, title: t("Setup complete"), subtitle: t("Your workspace is ready.") },
  ];
  const [status, setStatus] = useState<OnboardingStatus>(initialStatus);
  const [stepIdx, setStepIdx] = useState(() => {
    if (review) return 0;
    const saved = Math.min(Math.max((initialStatus.step || 1) - 1, 0), steps.length - 1);
    if (sessionAuthorized && saved === 2) return 3;
    return !sessionAuthorized && !accessReady && saved === 3 ? 2 : saved;
  });
  const [selection, setSelection] = useState(() => initialAssistants(initialStatus));
  const { backend, mixedEnabled, verifyBackend } = selection;
  const selectionOk = validAssistants(selection, status.backends);
  const policy = { primary_backend: backend, mixed_enabled: mixedEnabled, verify_backend: verifyBackend };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ message: string; detail?: string } | null>(null);
  const [credential, setCredential] = useState("");
  const [skippedCheck, setSkippedCheck] = useState(false);
  const [checking, setChecking] = useState(false);
  const cur = steps[stepIdx];
  const visibleSteps = steps.filter(s => !sessionAuthorized || s.id !== "access");
  const current = visibleSteps.indexOf(cur) + 1;
  const progress = t("Set up ZaoFu · Step {current} of {total}")
    .replace("{current}", String(current)).replace("{total}", String(visibleSteps.length));
  const preflightOk = status.preflight.every(check => check.ok || check.optional === true);
  const limited = status.preflight.some(check => !check.ok && check.optional === true);

  function showFailure(err: unknown) {
    const detail = err instanceof Error ? err.message : String(err);
    if (detail === "missing or invalid web action token/session" && !sessionAuthorized && !passcodeMode) {
      onSaveToken("");
      setStepIdx(2);
    }
    const message = projectEntryText(detail, t);
    setError(message !== detail ? { message } : { message: t("Could not save setup. Try again."), detail });
  }

  async function retryCheck() {
    setChecking(true);
    setError(null);
    try {
      setStatus(await getOnboarding());
    } catch {
      setError({ message: t("Environment check failed. Try again.") });
    } finally {
      setChecking(false);
    }
  }

  async function authorize() {
    if (!credential.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      if (passcodeMode) {
        const result = await onUnlock(credential);
        if (!result.ok) {
          setError({ message: result.reason ? projectEntryText(result.reason, t) : t("Authorization failed.") });
          return;
        }
      } else {
        onSaveToken(credential);
      }
      setCredential("");
    } catch (err) {
      showFailure(err);
    } finally {
      setBusy(false);
    }
  }

  async function persistStep(nextIdx: number, skip = false) {
    setError(null);
    if (cur.id === "preflight" && nextIdx > stepIdx) setSkippedCheck(skip);
    if (sessionAuthorized && nextIdx === 2) nextIdx = stepIdx < 2 ? 3 : 1;
    if (!accessReady) {
      setStepIdx(nextIdx);
      return;
    }
    setBusy(true);
    try {
      await updateOnboarding({
        action: "step",
        step: nextIdx + 1,
        ...policy,
      });
      setStepIdx(nextIdx);
    } catch (err) {
      showFailure(err);
    } finally {
      setBusy(false);
    }
  }
  async function finish(skip = false) {
    setBusy(true);
    setError(null);
    try {
      await updateOnboarding(skip ? { action: "skip" } : {
        action: review ? "step" : "complete", ...policy,
      });
      onDone();
    } catch (err) {
      showFailure(err);
    } finally {
      setBusy(false);
    }
  }

  const canContinue =
    (cur.id === "backend" && selectionOk)
    || (cur.id === "preflight" && preflightOk)
    || (cur.id === "access" && accessReady)
    || cur.id === "ready";

  return (
    <div style={overlay} data-testid="welcome-wizard">
      <div style={card} className="setup-card">
        {/* header + progress rail */}
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 4, marginBottom: 4 }}>
          <div style={{ fontSize: 11, letterSpacing: 0, color: TONE.muted, flex: "1 1 auto" }}>
            {review ? text("assistant.setup") : progress}
          </div>
          {!review && <button type="button" onClick={() => finish(true)} disabled={busy || checking || !accessReady} data-testid="welcome-skip"
            style={linkBtn}>{t("Skip all")}</button>}
          {accountControls}
        </div>
        {!review && <div style={{ display: "flex", gap: 6, alignItems: "center", margin: "8px 0 18px" }}>
          {visibleSteps.map((s) => (
            <button type="button" key={s.id} data-testid={`welcome-rail-${s.id}`}
              aria-label={s.title} aria-current={s.num - 1 === stepIdx ? "step" : undefined}
              disabled={busy || checking || s.num - 1 >= stepIdx}
              onClick={() => persistStep(s.num - 1)}
              style={{
                flex: 1, height: 4, padding: 0, border: 0, borderRadius: 2, cursor: s.num - 1 < stepIdx ? "pointer" : "default",
                background: s.num - 1 < stepIdx ? TONE.ok : s.num - 1 === stepIdx ? TONE.brand : TONE.line,
              }} />
          ))}
        </div>}
        <h2 style={{ margin: review ? "16px 0 6px" : "0 0 2px", fontSize: 18, textTransform: "none" }}>{cur.title}</h2>
        <div style={{ color: TONE.muted, fontSize: 13, marginBottom: 16 }}>{review ? text("assistant.review") : cur.subtitle}</div>
        {error ? (
          <div
            role="alert"
            data-testid="welcome-error"
            style={{ color: TONE.err, fontSize: 12.5, margin: "-6px 0 12px" }}
          >
            {error.message}
            {error.detail && <details><summary>{t("Technical details")}</summary>{error.detail}</details>}
          </div>
        ) : null}

        <div style={{ minHeight: "clamp(130px, 22vh, 220px)" }}>
          {cur.id === "backend" && (
            <AssistantPicker context="welcome" rows={status.backends} value={selection} disabled={busy}
              onChange={setSelection} onRefresh={setStatus} />
          )}

          {cur.id === "preflight" ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {status.preflight.map((c) => (
                <div key={c.name} data-testid={`welcome-preflight-${c.name}`}
                  style={{ display: "flex", gap: 10, alignItems: "baseline", fontSize: 13 }}>
                  <span style={{ color: c.ok ? TONE.ok : c.optional ? TONE.warn : TONE.err, fontWeight: 700 }}>{c.ok ? "✓" : c.optional ? "!" : "✗"}</span>
                  <span style={{ fontWeight: 600 }}>{c.name}</span>
                  <span style={{ color: c.ok ? TONE.muted : TONE.warn, fontSize: 12 }}>
                    {c.detail ? projectEntryText(c.detail, t) : t(c.ok ? "Passed" : "Missing")}
                  </span>
                </div>
              ))}
              {!preflightOk ? (
                <div style={{ marginTop: 8, fontSize: 12, color: TONE.warn }}>
                  {t("Install the missing dependencies and retry, or skip this step.")}
                  <button type="button" style={linkBtn} disabled={busy || checking} onClick={retryCheck}>
                    {t(checking ? "Checking environment…" : "Retry")}
                  </button>
                </div>
              ) : (
                <div style={{ marginTop: 8, fontSize: 12, color: limited ? TONE.warn : TONE.ok }}>
                  {limited ? t("Required checks passed. Optional features are unavailable.") : t("Environment ready.")}
                </div>
              )}
            </div>
          ) : null}

          {cur.id === "access" ? (
            <div>
              {!sessionAuthorized && (!accessReady || tokenPresent) && <form
                onSubmit={event => { event.preventDefault(); void authorize(); }}
                data-testid="welcome-action-token"
                style={{
                  display: "grid",
                  gridTemplateColumns: "minmax(0, 1fr) auto",
                  gap: 8,
                  alignItems: "center",
                  padding: 12,
                  border: `1px solid ${accessReady ? TONE.ok : TONE.line}`,
                  borderRadius: 8,
                  background: TONE.bg,
                }}
              >
                <input
                  aria-label={t(passcodeMode ? "Workspace passcode" : "Web action token")}
                  type="password"
                  value={credential}
                  onChange={(event) => setCredential(event.target.value)}
                  placeholder={t(passcodeMode ? "Enter passcode" : tokenPresent ? "Replace action token" : "Enter action token")}
                  style={{
                    minWidth: 0,
                    font: "inherit",
                    fontSize: 12.5,
                    padding: "7px 9px",
                    border: `1px solid ${TONE.line}`,
                    borderRadius: 6,
                    background: TONE.panel,
                    color: TONE.text,
                  }}
                />
                <button
                  type="submit"
                  disabled={!credential.trim() || busy}
                  style={ghostBtn}
                >
                  {t(passcodeMode ? "Unlock" : tokenPresent ? "Replace token" : "Save token")}
                </button>
              </form>}
              <div
                data-testid="welcome-access-status"
                style={{ marginTop: 12, fontSize: 13, color: accessReady ? TONE.ok : TONE.warn }}
              >
                {t(accessReady ? "This browser is authorized." : "Authorize this browser to finish setup.")}
              </div>
            </div>
          ) : null}

          {cur.id === "ready" ? (
            <div>
              <div style={{ display: "flex", gap: 16, flexWrap: "wrap", fontSize: 13, marginBottom: 16 }}>
                <span>{t("Coding assistant")} · <b>{assistantName(backend, status.backends) || t("Not specified")}</b></span>
                <span>{t("Team mode")} · <b>{t(mixedEnabled ? "Mixed team" : "Single assistant")}</b></span>
                {mixedEnabled && <span>{text("assistant.verifier")} · <b>{assistantName(verifyBackend, status.backends)}</b></span>}
                <span>{t("Environment check")} · {!preflightOk || skippedCheck ? t("Skipped") : limited ? t("Required checks passed") : t("Passed")}</span>
                <span>{t("Access")} · {t(accessReady ? "Authorized" : "Authorization required")}</span>
              </div>
              <div style={{ fontSize: 13, color: TONE.muted, marginBottom: 8 }}>
                {t("In the workspace, choose “Add Project” to open or initialize a project.")}
              </div>
            </div>
          ) : null}
        </div>

        {/* footer nav */}
        <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 6, marginTop: 20, paddingTop: 14, borderTop: `1px solid ${TONE.line}` }}>
          {review ? <>
            <button type="button" disabled={busy} onClick={onDone} style={ghostBtn}>{t("Cancel")}</button>
            <button type="button" data-testid="welcome-finish" disabled={busy || !selectionOk || !accessReady}
              onClick={() => finish()} style={{ ...primaryBtn, marginLeft: "auto" }}>{text("assistant.save")}</button>
          </> : <>
          <button type="button" disabled={stepIdx === 0 || busy || checking}
            onClick={() => persistStep(stepIdx - 1)} style={ghostBtn}>← {t("Back")}</button>
          <div style={{ flex: 1, textAlign: "center", fontSize: 12, color: TONE.faint }}>
            {current}/{visibleSteps.length}
          </div>
          {cur.id !== "ready" && cur.id !== "access" ? (
            <button type="button" disabled={busy || checking || (cur.id === "backend" && !selectionOk)} onClick={() => persistStep(stepIdx + 1, true)} style={linkBtn}>{t("Skip this step")}</button>
          ) : null}
          {cur.id === "ready" ? (
            <button type="button" data-testid="welcome-finish" disabled={busy || !accessReady}
              onClick={() => finish()} style={primaryBtn}>{t("Enter workspace")}</button>
          ) : (
            <button type="button" data-testid="welcome-continue" disabled={!canContinue || busy || checking}
              onClick={() => persistStep(stepIdx + 1)}
              style={{ ...primaryBtn, opacity: canContinue ? 1 : 0.4 }}>{t("Continue")} →</button>
          )}
          </>}
        </div>
      </div>
    </div>
  );
}

const overlay: React.CSSProperties = {
  position: "fixed", inset: 0, zIndex: 1000, background: "var(--bg)",
  display: "grid", gridTemplateColumns: "minmax(0, 1fr)", placeItems: "center", padding: 16, overflow: "hidden",
};
const card: React.CSSProperties = {
  boxSizing: "border-box", width: "100%", minWidth: 0, maxWidth: 640, overflowWrap: "anywhere",
  maxHeight: "calc(100dvh - 32px)", overflowY: "auto", background: "var(--panel)",
  border: "1px solid var(--line)", borderRadius: 12, padding: "22px clamp(12px, 4vw, 26px)",
  boxShadow: "0 20px 60px rgba(0,0,0,.25)",
};
const primaryBtn: React.CSSProperties = {
  font: "inherit", fontSize: 13, fontWeight: 600, padding: "8px 16px", borderRadius: 8,
  border: "1px solid var(--brand)", background: "var(--brand)", color: "oklch(1 0 0)", cursor: "pointer",
};
const ghostBtn: React.CSSProperties = {
  font: "inherit", fontSize: 13, padding: "7px 14px", borderRadius: 8,
  border: "1px solid var(--line)", background: "var(--panel)", color: "var(--text)", cursor: "pointer",
};
const linkBtn: React.CSSProperties = {
  font: "inherit", fontSize: 12, padding: "4px 8px", border: "none",
  background: "none", color: "var(--muted-foreground, #667)", cursor: "pointer", textDecoration: "underline",
};
