import { useEffect, useState } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import { AlertTriangle, RotateCcw, X } from "lucide-react";
import {
  previewMainBotRewind,
  rewindMainBotThread,
  type MainBotCheckpoint,
  type MainBotRewindPreview,
} from "../../api/mainBotClient";

interface MainBotRewindModalProps {
  projectId: string;
  threadId: string;
  checkoutId?: string;
  originalPrompt?: string;
  checkpoint: MainBotCheckpoint | null;
  onClose: () => void;
  onRewound: (editedPrompt: string | undefined, restoreFiles: boolean) => Promise<void>;
}

function FileList({ label, paths }: { label: string; paths: string[] }) {
  return (
    <div>
      <strong>{label} ({paths.length})</strong>
      {paths.map((path) => <div className="mono" key={path}>{path}</div>)}
    </div>
  );
}

export function MainBotRewindModal({
  projectId, threadId, checkoutId, originalPrompt, checkpoint, onClose, onRewound,
}: MainBotRewindModalProps) {
  const { t } = useUiPreferences();
  const [promptDraft, setPromptDraft] = useState(originalPrompt);
  const [preview, setPreview] = useState<MainBotRewindPreview | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!checkpoint) return;
    const { checkpoint_id: id } = checkpoint;
    const controller = new AbortController();
    const { signal } = controller;
    setError("");
    setPreview(null);
    queueMicrotask(async () => {
      if (signal.aborted) return;
      try {
        const data = await previewMainBotRewind(projectId, threadId, id, checkoutId, signal);
        if (signal.aborted) return;
        if (!data.preview_version || !data.head_sha || data.checkpoint_id !== id
          || (checkoutId && data.checkout_id !== checkoutId)
          || ![data.overwrite, data.preserve, data.staged].every(Array.isArray)) {
          setError("Cannot verify the selected checkpoint. Refresh the preview.");
          return;
        }
        setPreview(data);
      } catch (err) {
        if (!signal.aborted) setError(err instanceof Error ? err.message : "File preview unavailable");
      }
    });
    return () => controller.abort();
  }, [projectId, threadId, checkoutId, checkpoint, refresh]);

  async function confirm(restoreFiles: boolean) {
    if (busy || (restoreFiles && !preview)) return;
    setBusy(true);
    try {
      if (checkpoint) {
        await rewindMainBotThread(
          projectId, threadId, checkpoint.checkpoint_id, restoreFiles, checkoutId,
          restoreFiles ? preview?.preview_version : undefined,
        );
      }
    } catch (err) {
      setPreview(null);
      setBusy(false);
      setError(err instanceof Error ? err.message : "Rewind failed");
      return;
    }
    await onRewound(promptDraft, restoreFiles);
  }

  return (
    <div className="mb-modal-backdrop" role="presentation" onClick={busy ? undefined : onClose}>
      <div
        className="mb-modal-card mb-rewind-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t("Edit and Rewind")}
        data-testid="mb-rewind-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-modal-head">
          <div>
            <h3>{t(originalPrompt === undefined ? "Preview rewind" : "Edit & Rewind")}</h3>
            <p className="mb-muted">
              {checkpoint
                ? `${t("Checkpoint")} ${checkpoint.tree_sha.slice(0, 8)} · ${checkpoint.prompt_preview || checkpoint.turn_id}`
                : t("No checkpoint for this turn. You can load the prompt without changing the conversation.")}
            </p>
          </div>
          <button type="button" className="mb-icon-btn" aria-label={t("Close rewind modal")} disabled={busy} onClick={onClose}>
            <X size={15} />
          </button>
        </div>

        {promptDraft !== undefined && (
          <label className="mb-field">
            <span>{t("Prompt to restore into Composer")}</span>
            <textarea
              className="mb-memory-editor"
              data-testid="mb-rewind-prompt-input"
              rows={4}
              value={promptDraft}
              onChange={(e) => setPromptDraft(e.target.value)}
            />
          </label>
        )}

        {checkpoint && (
          <div className="mb-rewind-preview" data-testid="mb-rewind-preview">
            {error ? (
              <>
                <div role="alert">{t(error)}</div>
                <button type="button" className="mb-btn-ghost" onClick={() => setRefresh((n) => n + 1)}>
                  {t("Refresh preview")}
                </button>
              </>
            ) : preview ? (
              <>
                <div>{preview.branch || "Detached HEAD"} · {preview.head_sha.slice(0, 8)} · {t("Messages to hide")} ({preview.messages})</div>
                <FileList label={t("Overwrite or restore")} paths={preview.overwrite} />
                <FileList label={t("Keep current changes")} paths={preview.preserve} />
                {preview.staged.length > 0 && <FileList label={t("Keep staged changes")} paths={preview.staged} />}
                <div className="mb-muted">{t("Chat only keeps all files. Restoring files keeps the Git index and new untracked files.")}</div>
              </>
            ) : <div role="status">{t("Checking workspace changes…")}</div>}
          </div>
        )}

        <div className="mb-rewind-choice-row">
          <button
            type="button" className="mb-btn-ghost" data-testid="mb-rewind-modal-chat-only"
            disabled={busy} onClick={() => void confirm(false)}
          >
            <RotateCcw size={13} />
            <span>{t(checkpoint ? "Rewind Chat Only" : "Load into Composer")}</span>
          </button>
          <button
            type="button" className="mb-btn-danger-ghost" data-testid="mb-rewind-modal-chat-and-files"
            disabled={busy || !preview} onClick={() => void confirm(true)}
          >
            <AlertTriangle size={13} />
            <span>{t("Rewind Chat + Restore Files")}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
