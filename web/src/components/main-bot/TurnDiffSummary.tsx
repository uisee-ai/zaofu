import { createContext, useContext, useState, type ReactNode } from "react";
import { ReferencePreviewContext, previewFileRef } from "../agent-session/referencePreview";
import { PreviewDialog, type PreviewTarget } from "./ProjectHtmlPreview";
import { useDeliveries } from "./useThreadDelivery";
import { replyFilePath } from "./replyFilePath";
import { ChevronRight, FileDiff } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { ReviewView } from "./reviewModel";

export const TurnDiffContext = createContext<{
  turns?: ReviewView["turns"];
  checks?: ReviewView["checks"];
  root?: string;
  projectId: string;
  thread: string;
  checkoutId?: string;
  open: (checkpoint: string) => void;
} | null>(null);

function useReplyFile(turnId?: string) {
  const context = useContext(TurnDiffContext);
  const { t } = useUiPreferences();
  const turn = turnId && context?.turns?.find(row => row.turn_id === turnId);
  const [file, setFile] = useState<PreviewTarget>();
  const [unavailable, setUnavailable] = useState(false);
  const id = turn ? turn.checkpoint_id : "";
  function open(ref: string) {
    const path = replyFilePath(ref, context?.root);
    if (!path || !context?.checkoutId || (!id && /\.html?$/i.test(path))) {
      setUnavailable(true);
      return;
    }
    setUnavailable(false);
    setFile({ projectId: context.projectId, path, checkoutId: context.checkoutId,
      checkpoint: id ? { id, thread: context.thread, open: () => context.open(id) } : undefined });
  }
  const dialog = unavailable ? <span role="alert">{t("File unavailable in this workspace.")}</span>
    : file && file.projectId === context?.projectId && file.checkoutId === context.checkoutId
      && file.checkpoint?.id === (id || undefined) && <PreviewDialog target={file} onClose={() => setFile(undefined)} />;
  return { open, dialog };
}

export function ReplyFiles({ turnId, children }: { turnId?: string; children: ReactNode }) {
  const { open, dialog } = useReplyFile(turnId);
  return <ReferencePreviewContext.Provider value={item => open(previewFileRef(item))}>
    {children}{dialog}
  </ReferencePreviewContext.Provider>;
}

export function TurnDiffSummary({ turnId }: { turnId?: string }) {
  const context = useContext(TurnDiffContext);
  const { t } = useUiPreferences();
  const turn = turnId && context?.turns?.find(row => row.turn_id === turnId);
  const preview = useReplyFile(turnId);
  const delivery = useDeliveries();
  if (!context || !turn || !turn.checkpoint_id || !turn.changes?.files) return null;
  const checks = context.checks?.filter(item => !item.stale && item.tree && item.tree === turn.target_tree
    && item.head === turn.target_head) ?? [];
  const passed = checks.filter(check => check.status === "passed").length;
  const { files, additions, deletions, preview_path: page } = turn.changes;
  return (
    <div className="mb-turn-rollup">
      <button type="button" className="mb-rollup-pill" data-testid="mb-turn-changes"
        onClick={() => context.open(turn.checkpoint_id)}>
        <FileDiff size={14} aria-hidden />
        <span>{files} {t(files === 1 ? "file changed" : "files changed")}</span>
        {additions + deletions > 0 && <>
          <span className="mb-stat-add">+{additions}</span>
          <span className="mb-stat-del">−{deletions}</span>
        </>}
        <span>{t("View changes")}</span><ChevronRight size={13} aria-hidden />
      </button>
      {page && <button type="button" className="mb-rollup-pill" onClick={() => preview.open(page)}>
        {t("Preview")} <bdi>{page}</bdi>
      </button>}
      <div className="mb-verification">
        <span>{checks.length ? t("Script checks · {passed}/{total} passed")
          .replace("{passed}", String(passed)).replace("{total}", String(checks.length))
          : t("Script checks · no verified result")}</span>
        {page && (delivery?.browserEnabled
          ? <button type="button" className="mb-btn-ghost" onClick={delivery.openBrowser}>{t("Browser checks and evidence")}</button>
          : <span>{t("Browser · manual check required")}</span>)}
      </div>
      {preview.dialog}
    </div>
  );
}
