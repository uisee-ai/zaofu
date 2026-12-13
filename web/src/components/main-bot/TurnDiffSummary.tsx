import { createContext, useContext } from "react";
import { ChevronRight, FileDiff } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { ReviewView } from "./reviewModel";

export const TurnDiffContext = createContext<{
  turns?: ReviewView["turns"];
  open: (checkpoint: string) => void;
} | null>(null);

export function TurnDiffSummary({ turnId }: { turnId?: string }) {
  const context = useContext(TurnDiffContext);
  const { t } = useUiPreferences();
  const turn = turnId && context?.turns?.find(row => row.turn_id === turnId);
  if (!context || !turn || !turn.checkpoint_id || !turn.changes?.files) return null;
  const { files, additions, deletions } = turn.changes;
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
    </div>
  );
}
