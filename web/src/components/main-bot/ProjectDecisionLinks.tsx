import { useEffect, useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import type { OperatorInboxItem } from "../../api/types";
import { decisionChange } from "./mainBotRecovery";
import { useTeamText } from "./useAgentTeam";
import "../webchat/DecisionReview.css";

export function ProjectDecisionLinks({ project, workflow = false }: { project: string; workflow?: boolean }) {
  const l = useTeamText();
  const [data, setData] = useState<{ pending: OperatorInboxItem[]; recent: OperatorInboxItem[] }>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let flight: AbortController;
    function load() {
      flight?.abort();
      const controller = new AbortController();
      flight = controller;
      mbFetch<NonNullable<typeof data>>(project, "/decision-links", { signal: controller.signal })
        .then(result => { if (!controller.signal.aborted) { setData(result); setFailed(false); } })
        .catch(() => { if (!controller.signal.aborted) { setData(undefined); setFailed(true); } });
    }
    setData(undefined);
    setFailed(false);
    load();
    window.addEventListener("focus", load);
    window.addEventListener(decisionChange, load);
    return () => { flight.abort(); window.removeEventListener("focus", load); window.removeEventListener(decisionChange, load); };
  }, [project]);
  const visible = (items: OperatorInboxItem[] = []) => items.filter(item => !workflow || item.subject_type === "task_workflow");
  const pending = visible(data?.pending), recent = visible(data?.recent);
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
