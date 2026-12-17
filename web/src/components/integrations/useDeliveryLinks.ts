import { useEffect, useMemo, useState } from "react";
import { getProjectDeliveries } from "../../api/client";
import type { Task } from "../../api/types";

type Member = Task & { feature_id?: string; parent_task_id?: string; source_key?: string };
type Links = Pick<Member, "feature_id" | "parent_task_id" | "source_key">;

// Board snapshots omit active task contracts. Use only relationship keys from
// the execution projection, retaining the board's lifecycle and terminal facts.
export function useDeliveryLinks(project: string, tasks: Task[] | undefined) {
  const signature = JSON.stringify(tasks?.map((t) => [t.id, t.task_card?.execution?.workflow_run_id]) ?? []);
  const [result, store] = useState<{ project: string; links: Map<string, Links>; partial: boolean }>();
  const enabled = !!project && !!tasks?.length;
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const links = new Map<string, Links>();
    async function load() {
      const cursors = new Set<string>();
      let cursor = "";
      do {
        cursors.add(cursor);
        const page = await getProjectDeliveries(
          project,
          { scope: "active", detail: "execution", limit: 200, cursor },
          controller.signal,
        );
        if (controller.signal.aborted) return;
        if (page.project_id !== project || !Array.isArray(page.items))
          throw new Error("Delivery projection unavailable");
        for (const { id, feature_id, parent_task_id, source_key } of page.items as Member[]) {
          if (feature_id || parent_task_id || source_key) links.set(id, { feature_id, parent_task_id, source_key });
        }
        if (!page.has_more) break;
        cursor = page.next_cursor;
        if (!cursor || cursors.has(cursor)) throw new Error("Invalid delivery cursor");
      } while (!controller.signal.aborted);
      if (!controller.signal.aborted) store({ project, links, partial: false });
    }
    void load().catch(() => {
      if (!controller.signal.aborted) store({ project, links, partial: true });
    });
    return () => controller.abort();
  }, [project, enabled, signature]);
  const visible = enabled && result?.project === project ? result : undefined;
  return {
    partial: visible?.partial,
    tasks: useMemo(
      () =>
        tasks?.map((t) => {
          const ids = visible?.links.get(t.id);
          return ids ? { ...t, contract: { ...ids, ...t.contract } } : t;
        }),
      [visible, tasks],
    ),
  };
}
