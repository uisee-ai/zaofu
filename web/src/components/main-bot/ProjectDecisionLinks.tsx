import { useChatAccess } from "../../app/navigationReads";
import { useEffect, useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import type { OperatorInboxItem } from "../../api/types";
import { decisionChange } from "./mainBotRecovery";
import { useTeamText } from "./useAgentTeam";
import "../webchat/DecisionReview.css";

export function ProjectDecisionLinks({ project, workflow = false }: { project: string; workflow?: boolean }) {
  const l = useTeamText();
  const access = useChatAccess();
  type Decisions = { pending: OperatorInboxItem[]; recent: OperatorInboxItem[] };
  const [result, setResult] = useState<{ access: typeof access; data: Decisions }>();
  const data = result?.access === access ? result.data : undefined;
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let flight: AbortController | undefined;
    let visibleIds: Set<string> | undefined;
    let pendingIds: Set<string> | undefined;
    function matches(ids: Set<string>) {
      const current = visibleIds;
      return current && ids.size === current.size && [...ids].every(id => current.has(id));
    }
    function reconcile(ids: Set<string> | null) {
      if (!ids) {
        flight?.abort();
        setResult(undefined);
        setFailed(true);
        return;
      }
      // The count response cannot supply links. Hide obsolete ones immediately
      // and compare the latest IDs again when a slower full read settles.
      const changed = !matches(ids);
      if (changed) setResult(undefined);
      if (flight) pendingIds = ids;
      else if (changed) load();
    }
    function load() {
      if (!access.allows("decision-links")) return;
      flight?.abort();
      pendingIds = undefined;
      const controller = new AbortController();
      flight = controller;
      mbFetch<Decisions>(project, "/decision-links", { signal: controller.signal })
        .then(data => {
          if (controller.signal.aborted) return;
          flight = undefined;
          visibleIds = new Set(data.pending?.map(item => item.id));
          if (pendingIds && !matches(pendingIds)) { load(); return; }
          setResult({ access, data });
          setFailed(false);
        })
        .catch(error => {
          if (controller.signal.aborted) return;
          flight = undefined;
          visibleIds = undefined;
          access.reject("decision-links", error);
          setResult(undefined);
          setFailed(true);
        });
    }
    setResult(undefined);
    setFailed(false);
    if (!access.allows("decision-links")) return;
    const stop = access.observeDecisionIds(reconcile);
    load();
    window.addEventListener("focus", load);
    window.addEventListener(decisionChange, load);
    return () => { stop(); flight?.abort(); window.removeEventListener("focus", load); window.removeEventListener(decisionChange, load); };
  }, [project, access]);
  const visible = (items: OperatorInboxItem[] = []) => items.filter(item => !workflow || item.subject_type === "task_workflow");
  const pending = visible(data?.pending), recent = visible(data?.recent);
  if (!access.allows("decision-links")) return <small role="status">{l("授权后可查看个人决策", "Authorize this session to view personal decisions.")}</small>;
  if (failed) return <small role="status">{l("决策列表暂不可用", "Decision list unavailable")}</small>;
  if (!pending.length && !recent.length) return null;
  function originLink(item: OperatorInboxItem) {
    const params = new URLSearchParams(item.deep_link?.split("?")[1]);
    params.set("fromEntry", workflow ? "workflows" : "project");
    return "?" + params;
  }
  const links = (items: OperatorInboxItem[]) => <ul>{items.map(item =>
    <li key={item.id}><a href={originLink(item)}>{item.title} · {item.summary}</a></li>)}</ul>;
  return <section className="decision-review" data-testid="project-decisions">
    {pending.length > 0 && <><strong>{l("需要你决定", "Needs your decision")} · {pending.length}</strong>{links(pending)}</>}
    {recent.length > 0 && <details><summary>{l("最近的决策回执", "Recent decision receipts")}</summary>{links(recent)}</details>}
  </section>;
}
