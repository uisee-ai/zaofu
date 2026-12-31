import { useEffect, useMemo, useState } from "react";
import { getProjectDeliveries, getWorkflowRequests } from "../../api/client";
import type { Task } from "../../api/types";

type Member = Task & { feature_id?: string; parent_task_id?: string; source_key?: string };
type Links = Pick<Member, "feature_id" | "parent_task_id" | "source_key">;

// Older servers lack inline relationships. Keep their paginated fallback until
// all active rows carry the three relationship fields.
export function useDeliveryLinks(project: string, tasks: Task[] | undefined, seq?: number) {
  const signature = JSON.stringify(tasks?.map((t) => [t.id, t.task_card?.execution?.workflow_run_id]) ?? []);
  const [result, store] = useState<{ project: string; links: Map<string, Links>; partial: boolean }>();
  const enabled = !!project && !!tasks?.length;
  const needLinks = enabled && tasks.some(t => !t.contract || !("source_key" in t.contract)
    || !("parent_task_id" in t.contract) || !("feature_id" in t.contract));
  useEffect(() => {
    if (!needLinks) return;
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
  }, [project, needLinks, signature]);
  const needsRequests = enabled && tasks.some(t =>
    (!t.task_card?.execution?.request_id && !t.task_card?.execution?.workflow_run_id) ||
    (t.status === "backlog" && !t.parent_task_id && !t.contract?.parent_task_id));
  const requests = useTaskRequests(project, needsRequests, seq);
  const visible = needLinks && result?.project === project ? result : undefined;
  return {
    partial: visible?.partial || requests?.partial,
    requests: requests?.items,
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

export function useTaskRequests(project: string, needsRequests: boolean, seq?: number) {
  const [proposals, setProposals] = useState<{ project: string; items: Record<string, unknown>[]; partial: boolean }>();
  useEffect(() => {
    if (!needsRequests) return;
    const controller = new AbortController();
    void getWorkflowRequests(project, controller.signal).then(({ items }) => {
      if (!controller.signal.aborted) setProposals({ project, items: items ?? [], partial: false });
    }).catch(() => {
      if (!controller.signal.aborted) setProposals({ project, items: [], partial: true });
    });
    return () => controller.abort();
  }, [project, needsRequests, seq]);

  return needsRequests && proposals?.project === project ? proposals : undefined;
}
