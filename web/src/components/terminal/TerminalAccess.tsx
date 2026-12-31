import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { SquareTerminal, X } from "lucide-react";
import { getWebSession } from "../../api/client";
import { localWebActionToken, normalizeWebActionToken } from "../../api/dashboardLaunch";
import type { dashboardActionAccess } from "../../app/dashboardActionAccess";
import { useUiPreferences } from "../../app/UiPreferences";
import type { TerminalRejectionHandler } from "./api";

export interface TerminalAccessProps {
  access: ReturnType<typeof dashboardActionAccess>;
  onSession: (session: Awaited<ReturnType<typeof getWebSession>>) => void;
  onSaveToken: (token: string) => void;
  onUnlockSession: (passcode: string) => Promise<{ ok: boolean }>;
  onClose: () => void;
}

type Phase = "ready" | "checking" | "denied" | "retrying" | "failed";

export function TerminalAccess({
  access, onSession, onSaveToken, onUnlockSession, onClose, children,
}: TerminalAccessProps & { children: (onRejected: TerminalRejectionHandler) => ReactNode }) {
  const [phase, setPhase] = useState<Phase>("ready");
  const tokenInUse = access.hasToken ? localWebActionToken() : "";
  const reject = useCallback<TerminalRejectionHandler>((error) => {
    // A socket revocation in token-only mode is terminal-specific. Keep its close reason.
    if (!error && (access.mode === "token_required" || access.mode === "local_trusted")) return;
    // A delayed rejection must not clear a replacement token saved in another tab.
    if (error?.tokenRejected && tokenInUse && tokenInUse === localWebActionToken()) onSaveToken("");
    setPhase("checking");
  }, [access.mode, onSaveToken, tokenInUse]);

  // Recheck the Dashboard session, never replay a create, takeover or other write.
  useEffect(() => {
    if (phase !== "checking" && phase !== "retrying") return;
    let cancelled = false;
    getWebSession().then(session => {
      if (cancelled) return;
      onSession(session);
      setPhase(phase === "checking" ? "denied" : "ready");
    }).catch(() => { if (!cancelled) setPhase("failed"); });
    return () => { cancelled = true; };
  }, [phase, onSession]);

  const { t } = useUiPreferences();
  const dialog = useRef<HTMLDialogElement>(null);
  const [useToken, setUseToken] = useState(false);
  const [unlocking, setUnlocking] = useState(false);
  const [unlockFailed, setUnlockFailed] = useState(false);
  const ready = access.actionReady && phase === "ready";
  const checking = !access.mode || phase === "checking" || phase === "retrying";
  const canAuthorize = !checking && phase !== "failed" && !access.actionReady;
  const token = canAuthorize && access.showTokenRow && (!access.passcodeRequired || useToken);
  const passcode = canAuthorize && access.passcodeRequired && !token;
  const readOnly = access.mode === "read_only";
  const credential = token || passcode;

  useLayoutEffect(() => {
    const el = dialog.current;
    if (!el) return;
    el.showModal();
    return () => el.close();
  }, [ready]);

  if (ready) return children(reject);

  const message = checking ? t("Checking terminal access…")
    : phase === "failed" ? t("Could not verify your session. Check the connection and try again.")
    : readOnly ? t("This workspace is read-only. Terminal access requires write permission.")
    : token ? (phase === "denied" ? t("The action token was rejected. Enter a valid token.")
      : t("This workspace uses an action token. Enter it to connect."))
    : passcode ? t("Unlock this workspace to connect to the terminal.")
    : t("The terminal did not accept your session. Check that the terminal and Dashboard use the same service.");

  return (
    <dialog className="terminal-access" ref={dialog} aria-labelledby="terminal-access-title" onCancel={onClose}>
      <header>
        <SquareTerminal size={18} />
        <strong id="terminal-access-title">{t("Terminal")}</strong>
        <button type="button" aria-label={t("Close terminal dock")} onClick={onClose}><X size={16} /></button>
      </header>
      <p role="status">{message}</p>
      {!checking && !readOnly && (
        <form onSubmit={async event => {
          event.preventDefault();
          if (unlocking) return;
          if (!credential) { setPhase("retrying"); return; }
          const input = event.currentTarget.elements.namedItem("credential") as HTMLInputElement;
          const value = input.value;
          input.value = "";
          if (token) {
            if (!normalizeWebActionToken(value)) {
              input.reportValidity();
              return;
            }
            onSaveToken(value);
            setPhase("ready");
            return;
          }
          setUnlocking(true);
          try {
            const result = await onUnlockSession(value);
            setUnlockFailed(!result.ok);
            if (result.ok) setPhase("ready");
          } catch { setUnlockFailed(true); }
          finally { setUnlocking(false); }
        }}>
          {credential && <input key={token ? "token" : "passcode"} name="credential" type="password" autoComplete="off"
            aria-label={token ? t("Action token") : t("Workspace passcode")} required disabled={unlocking} />}
          {passcode && unlockFailed && <span role="alert">{t("Could not unlock the workspace. Check the passcode and try again.")}</span>}
          <footer>
            {credential && access.showTokenRow && access.passcodeRequired &&
              <button type="button" disabled={unlocking} onClick={() => { setUseToken(!useToken); setUnlockFailed(false); }}>
                {token ? t("Use passcode") : t("Use action token")}
              </button>}
            <button className="primary-action" type="submit" disabled={unlocking}>
              {token ? t("Connect") : passcode ? t("Unlock") : t("Reconnect")}
            </button>
          </footer>
        </form>
      )}
    </dialog>
  );
}
