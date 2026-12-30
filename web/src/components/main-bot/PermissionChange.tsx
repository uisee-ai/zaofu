import { useEffect, useState } from "react";
import type { WebChatTurn } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import { PERMISSION_TIERS, type PermissionTier } from "./types";

function turnTier(turn?: WebChatTurn | null) {
  if (turn?.request?.payload?.text_only) return "text";
  return PERMISSION_TIERS.find(row => row.profile === turn?.permission_profile)?.id;
}

// Remember only an explicit change made in this composer while the original turn ran.
export function usePermissionChange(active: WebChatTurn | null | undefined, turns: WebChatTurn[],
  checkout: string | undefined, tier: PermissionTier, select: (next: PermissionTier) => void,
  busy: boolean, submit: (mode: "send", followup: string) => Promise<void>) {
  const { t } = useUiPreferences();
  const [pending, setPending] = useState<{ id: string; checkout: string; next: PermissionTier }>();
  const turn = pending && turns.find(item => item.turn_id === pending.id);
  const current = turnTier(active);
  const label = (id: PermissionTier) => t(PERMISSION_TIERS.find(row => row.id === id)!.label);
  const changed = current && current !== tier;
  const invalid = pending && (pending.checkout !== checkout || (!busy && tier !== pending.next)
    || (active && pending.id !== active.turn_id)
    || (turn && turns.some(item => item.created_at > turn.created_at)));
  useEffect(() => {
    if (!pending) return;
    if (invalid || turn?.state === "cancelled") {
      setPending(undefined);
      if (pending.next === "full" && tier === "full") select("ask");
    }
  }, [pending, invalid, turn?.state, select, tier]);

  function choose(next: PermissionTier) {
    const original = active?.request?.checkout_id || active?.request?.payload?.checkout_id;
    setPending(active && current && next !== current && current !== "text" && next !== "text"
      && checkout && (!original || original === checkout)
      ? { id: active.turn_id, next, checkout } : undefined);
    select(next);
  }
  const ready = !active && !invalid && turn && ["completed", "failed", "interrupted"].includes(turn.state);
  const notice = changed ? <div className="mb-permission-change" role="status">
    {t("This turn still uses {current}. Next message uses {next}.")
      .replace("{current}", label(current)).replace("{next}", label(tier))}
  </div> : ready ? <div className="mb-permission-change">
    <button type="button" disabled={busy} onClick={() => {
      setPending(undefined);
      void submit("send", t("Continue my previous request with the new permissions. Keep the original constraints and skip completed steps."));
    }}>{t("Continue previous task with {next}").replace("{next}", label(tier))}</button>
    <button type="button" onClick={() => { setPending(undefined); select("ask"); }}>{t("Cancel")}</button>
  </div> : null;
  return { choose, notice };
}
