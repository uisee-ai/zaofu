import { useState } from "react";
import { AlertTriangle, History, RotateCcw, X } from "lucide-react";
import type { MainBotCheckpoint } from "../../api/mainBotClient";

interface MainBotRewindModalProps {
  originalPrompt: string;
  checkpoint: MainBotCheckpoint | null;
  busy: boolean;
  onClose: () => void;
  onConfirm: (editedPrompt: string, restoreFiles: boolean) => Promise<void>;
}

export function MainBotRewindModal({
  originalPrompt,
  checkpoint,
  busy,
  onClose,
  onConfirm,
}: MainBotRewindModalProps) {
  const [promptDraft, setPromptDraft] = useState(originalPrompt);

  return (
    <div className="mb-modal-backdrop" role="presentation" onClick={onClose}>
      <div
        className="mb-modal-card mb-rewind-modal"
        role="dialog"
        aria-modal="true"
        aria-label="Edit and Rewind"
        data-testid="mb-rewind-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-modal-head">
          <div>
            <h3>Edit &amp; Rewind</h3>
            <p className="mb-muted">
              {checkpoint
                ? `Checkpoint tree ${checkpoint.tree_sha.slice(0, 8)} on ${checkpoint.branch || "HEAD"} is available.`
                : "No Git checkpoint recorded for this turn — you can still edit and rewind conversation context."}
            </p>
          </div>
          <button
            type="button"
            className="mb-icon-btn"
            aria-label="Close rewind modal"
            onClick={onClose}
          >
            <X size={15} />
          </button>
        </div>

        <label className="mb-field">
          <span>Prompt to restore into Composer</span>
          <textarea
            className="mb-memory-editor"
            data-testid="mb-rewind-prompt-input"
            rows={4}
            value={promptDraft}
            onChange={(e) => setPromptDraft(e.target.value)}
          />
        </label>

        <div className="mb-rewind-choice-row">
          <button
            type="button"
            className="mb-btn-ghost"
            data-testid="mb-rewind-modal-chat-only"
            disabled={busy}
            onClick={() => void onConfirm(promptDraft, false)}
          >
            <RotateCcw size={13} />
            <span>{checkpoint ? "Rewind Chat Only" : "Load into Composer"}</span>
          </button>
          <button
            type="button"
            className="mb-btn-danger-ghost"
            data-testid="mb-rewind-modal-chat-and-files"
            disabled={busy || !checkpoint}
            title={
              checkpoint
                ? "Restore workspace files from hidden Git ref checkpoint and rewind conversation"
                : "No Git checkpoint available for this turn"
            }
            onClick={() => void onConfirm(promptDraft, true)}
          >
            <AlertTriangle size={13} />
            <span>Rewind Chat + Restore Files</span>
          </button>
        </div>

        {checkpoint && (
          <div className="mb-rewind-meta mono">
            <History size={12} />
            <span>{checkpoint.git_ref || checkpoint.ref_name || checkpoint.checkpoint_id}</span>
          </div>
        )}
      </div>
    </div>
  );
}
