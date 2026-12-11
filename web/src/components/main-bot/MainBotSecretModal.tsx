import { useRef, useState } from "react";
import { KeyRound, X } from "lucide-react";
import { storeMainBotSecret } from "../../api/mainBotClient";
import type { ComposerChip } from "./types";

interface MainBotSecretModalProps {
  projectId: string;
  threadId: string;
  onClose: () => void;
  onStored: (chip: ComposerChip, mode: string) => void;
  onError: (msg: string) => void;
}

export function MainBotSecretModal({
  projectId,
  threadId,
  onClose,
  onStored,
  onError,
}: MainBotSecretModalProps) {
  const [secretName, setSecretName] = useState("");
  const [secretBusy, setSecretBusy] = useState(false);
  const secretValueInputRef = useRef<HTMLInputElement>(null);

  // Read DOM ref -> CLEAR DOM VALUE IMMEDIATELY -> POST -> insert opaque secret-ref chip!
  const handleStoreSecret = async () => {
    const rawVal = secretValueInputRef.current?.value ?? "";
    const label = secretName.trim() || "api_secret";
    if (!rawVal.trim()) return;
    if (secretValueInputRef.current) {
      secretValueInputRef.current.value = "";
    }
    setSecretBusy(true);
    try {
      const res = await storeMainBotSecret(projectId, {
        name: label,
        value: rawVal,
        thread_id: threadId,
      });
      onStored(
        {
          id: `secret:${res.secret_ref}`,
          kind: "secret",
          label: `${res.name} (0600)`,
          detail: res.secret_ref,
          value: res.secret_ref,
        },
        res.mode,
      );
      onClose();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to store secret");
    } finally {
      setSecretBusy(false);
    }
  };

  return (
    <div className="mb-modal-backdrop" role="presentation" onClick={onClose}>
      <div
        className="mb-modal-card"
        role="dialog"
        aria-modal="true"
        aria-label="Zero-Transcript Secret Vault"
        data-testid="mb-secret-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-modal-head">
          <div>
            <h3>Secret Vault (0600)</h3>
            <p className="mb-muted">
              Stored privately under state dir with 0600 permissions. Only an opaque <code className="mb-inline-code mono">secret-ref:</code> handle enters chat &amp; events.
            </p>
          </div>
          <button
            type="button"
            className="mb-icon-btn"
            aria-label="Close secret modal"
            onClick={onClose}
          >
            <X size={15} />
          </button>
        </div>
        <div className="mb-modal-fields">
          <label className="mb-field">
            <span>Secret name</span>
            <input
              type="text"
              className="mb-inline-input"
              data-testid="mb-secret-name-input"
              placeholder="e.g. openai_api_key"
              value={secretName}
              onChange={(e) => setSecretName(e.target.value)}
            />
          </label>
          <label className="mb-field">
            <span>Secret value (cleared from DOM before submit)</span>
            <input
              ref={secretValueInputRef}
              type="password"
              autoComplete="off"
              className="mb-inline-input"
              data-testid="mb-secret-value-input"
              placeholder="Paste secret value…"
            />
          </label>
        </div>
        <div className="mb-modal-foot">
          <button type="button" className="mb-btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="mb-btn-primary"
            data-testid="mb-secret-submit-btn"
            disabled={secretBusy}
            onClick={() => void handleStoreSecret()}
          >
            <KeyRound size={13} /> Store &amp; Insert Ref
          </button>
        </div>
      </div>
    </div>
  );
}
