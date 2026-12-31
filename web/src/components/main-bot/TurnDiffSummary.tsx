import { createContext, useContext, useState, type ReactNode } from "react";
import { ReferencePreviewContext, previewFileRef } from "../agent-session/referencePreview";
import type { FileWorkspace } from "./useFileWorkspace";
import { useDeliveries } from "./useThreadDelivery";
import { fileKind, fileLink } from "./fileWorkspace";
import { ChevronRight, FileDiff } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { ReviewView } from "./reviewModel";

export const TurnDiffContext = createContext<{
  files: FileWorkspace;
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
  const [unavailable, setUnavailable] = useState(false);
  const id = turn ? turn.checkpoint_id : "";
  function open(ref: string, keep?: boolean) {
    const target = fileLink(ref, context?.root);
    if (!target || !context?.checkoutId || (!id && /\.html?$/i.test(target.path))) {
      setUnavailable(true);
      return;
    }
    setUnavailable(false);
    context.files.open({ ...target, comparison: id }, keep);
  }
  const error = unavailable && <span role="alert">{t("File unavailable in this workspace.")}</span>;
  return { open, error };
}

export function ReplyFiles({ turnId, children }: { turnId?: string; children: ReactNode }) {
  const { open, error } = useReplyFile(turnId);
  return <ReferencePreviewContext.Provider value={(item, keep) => open(previewFileRef(item) + (item.ref.anchor || ""), keep)}>
    {children}{error}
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
      {page && <button type="button" className="mb-rollup-pill" onClick={e => preview.open(page, e.detail >= 2)}>
        {t("Preview")} <bdi>{page}</bdi>
      </button>}
      <div className="mb-verification">
        <span>{checks.length ? t("Script checks · {passed}/{total} passed")
          .replace("{passed}", String(passed)).replace("{total}", String(checks.length))
          : t("Script checks · no verified result")}</span>
        {page && fileKind(page) === "html" && (delivery?.browserEnabled
          ? <button type="button" className="mb-btn-ghost" onClick={delivery.openBrowser}>{t("Browser checks and evidence")}</button>
          : <span>{t("Browser · manual check required")}</span>)}
      </div>
      {preview.error}
    </div>
  );
}
