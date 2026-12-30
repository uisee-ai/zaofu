import { useCallback, useEffect, useRef, useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { PERMISSION_TIERS, type PermissionTier } from "./types";
import { useThreadPermission } from "./useAgentModelPicker";

type Saved = { tier: PermissionTier; revision: string; revoked: boolean };
type State = { key: string; tier: PermissionTier; revision?: string; busy?: boolean; warning?: string };

export function useChatPermission(project: string, thread: string, checkout: string | undefined, managed: boolean) {
  const { t } = useUiPreferences();
  const [local, selectLocal] = useThreadPermission(project, thread);
  const key = JSON.stringify([project, thread, checkout, managed]);
  const path = "/threads/" + encodeURIComponent(thread) + "/permission?checkout_id=" + encodeURIComponent(checkout ?? "");
  const [checking, check] = useState(false);
  const [data, set] = useState<State>();
  const current = data?.key === key ? data : undefined;
  const ticket = useRef(0);
  const saving = useRef(false);
  const request = useCallback(async (choice?: {tier: PermissionTier; revision: string}) => {
    const result = await mbFetch<Saved>(project, path, {
      ...(choice ? { method: "POST" as const, body: choice } : {}),
      signal: AbortSignal.timeout(12000),
    });
    if (!result.revision || typeof result.revision !== "string" || typeof result.revoked !== "boolean"
      || !PERMISSION_TIERS.some(tier => tier.id === result.tier) || (choice && result.tier !== choice.tier)) {
      throw new Error("Invalid permission response");
    }
    return result;
  }, [project, path]);

  const load = useCallback(async (expected?: string) => {
    if (!managed || checkout === undefined || saving.current) return false;
    const id = ++ticket.current;
    try {
      const result = await request();
      if (ticket.current !== id) return false;
      // Never raise privileges from an unseen revision on an already open tab.
      if (result.revoked || (expected && result.revision !== expected)) {
        set({ key, tier: "ask", revision: result.revision, warning: "Permissions changed. Review this chat before sending." });
        if (result.revoked) {
          const reset = await request({tier: "ask", revision: result.revision});
          if (ticket.current === id) set({key, tier: "ask", revision: reset.revision,
            warning: "Full Access is no longer available. Switched to Ask."});
        }
        return false;
      }
      set({ key, tier: result.tier, revision: result.revision });
      return result.tier === "full";
    } catch {
      if (ticket.current === id) set({key, tier: "ask", warning: "Could not verify permissions. Using Ask."});
      return false;
    }
  }, [key, managed, checkout, request]);

  useEffect(() => {
    saving.current = false;
    set(undefined);
    void load();
    return () => { ticket.current++; };
  }, [load]);

  const tier = managed ? current?.tier ?? "ask" : local;
  const revision = current?.revision;
  useEffect(() => {
    if (!managed || !revision || tier !== "full" || current?.busy) return;
    const check = () => { if (!document.hidden) void load(revision); };
    const timer = window.setInterval(check, 60000);
    window.addEventListener("focus", check);
    return () => { clearInterval(timer); window.removeEventListener("focus", check); };
  }, [load, managed, tier, revision, current?.busy]);

  const choose = useCallback((next: PermissionTier) => {
    if (!managed) return selectLocal(next);
    if (checkout === undefined || saving.current) return;
    const id = ++ticket.current;
    saving.current = true;
    // Apply reductions immediately. Never show Full Access before the server accepts it.
    set({key, tier: next === "full" ? "ask" : next, busy: true});
    void (async () => {
      try {
        const previous = revision ?? (await request()).revision;
        if (ticket.current !== id) return;
        const saved = await request({tier: next, revision: previous});
        if (ticket.current === id) set({key, tier: saved.tier, revision: saved.revision});
      } catch {
        if (ticket.current === id) set({key, tier: "ask", warning: next === "full"
          ? "Full Access could not be enabled. Using Ask."
          : "Could not save permissions. Using Ask here. Check again before reopening."});
      } finally {
        if (ticket.current === id) saving.current = false;
      }
    })();
  }, [managed, selectLocal, checkout, key, request, revision]);

  return { tier, choose, busy: managed && (!current || !!current.busy || checking),
    warning: current?.warning ? t(current.warning) : "",
    confirm: async () => {
      if (!managed) return true;
      if (checking || !revision || saving.current) return false;
      check(true);
      try { return await load(revision); }
      finally { check(false); }
    } };
}
