import { useUiPreferences } from "../../app/UiPreferences";
import type { LoopViewProjection } from "../../api/types";

/** Compare only admitted task identities with identity-bound observations. */
export function LoopPlanComparison({ view }: { view: LoopViewProjection }) {
  const zh = useUiPreferences().language === "zh-CN";
  const timeline = view.timeline;
  const baseline = timeline?.baseline;
  const byId = new Map((timeline?.tasks ?? []).map(task => [task.id, task]));
  const planned = new Set(baseline?.task_ids ?? []);
  const additional = (timeline?.tasks ?? []).filter(task => task.attempts.length && !planned.has(task.id));
  return <details className="loop-plan-comparison" data-testid="loop-plan-comparison">
    <summary>{zh ? "计划与实际" : "Plan vs actual"} <small>{baseline
      ? (zh ? "内核记录的准入任务" : "Admitted tasks")
      : (zh ? "没有准入任务记录" : "No admission record")}</small></summary>
    {!baseline ? <p>{zh ? "当前范围没有准入任务记录，无法比较计划与执行。" : "No admitted task list is available for this scope."}</p> : <>
      {zh ? <p>来源 {baseline.event_id} · 任务计划摘要 {baseline.task_map_digest.slice(0, 12)} · 事件 {baseline.seq}。清单来自事件记录，未重新校验文件；状态只表示观察到的尝试，不代表任务已验收。</p> :
        <p>Source {baseline.event_id} · Digest {baseline.task_map_digest.slice(0, 12)} · Event {baseline.seq}. Admission comes from the event record. Attempts do not indicate acceptance.</p>}
      <div className="loop-plan-rows">{baseline.task_ids.map(id => {
        const task = byId.get(id);
        return <div key={id}><strong>{id}</strong><span>{task?.attempts.length ? (zh ? `已观察 ${task.attempts.length} 次尝试` : `${task.attempts.length} attempts observed`) : (zh ? "尚未观察到尝试" : "No attempts observed")}</span></div>;
      })}</div>
      {additional.length > 0 && <p>{zh ? "计划外或关联未确认的任务 " : "Additional or unconfirmed tasks " }{additional.map(task => task.id).join(zh ? "、" : ", ")}</p>}
    </>}
    <p>{zh ? "缺少计划耗时、成本基线或可靠预测依据，暂不显示偏差、预计完成时间和成本预测。" : "Duration or cost baselines are unavailable. Variance, ETA and cost forecasts are omitted."}</p>
  </details>;
}
