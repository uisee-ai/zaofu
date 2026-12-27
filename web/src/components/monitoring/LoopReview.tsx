import {
  ArrowRight,
  ArrowUpRight,
  Check,
  CircleDashed,
  CornerDownRight,
  GitBranch,
  GitCompareArrows,
  Link2,
} from "lucide-react";
import { useState } from "react";
import { getTraceEventRaw } from "../../api/client";
import type { LoopEventRef, LoopEvidence, LoopViewProjection } from "../../api/types";
import { statusText, duration, groups, ms, time, tone, traceUrl, useLabels, type Interval } from "./model";

export function EvidenceLink({ item, params }: { item?: LoopEventRef; params: URLSearchParams }) {
  const l = useLabels();
  if (!item) return <small>{l("暂无可定位事件", "No verified event")}</small>;
  const label = (
    <>
      #{item.seq} · {item.type}
    </>
  );
  return item.trace_id ? (
    <a className="mo-ref" href={traceUrl(params, item)}>
      {label}
      <ArrowUpRight />
    </a>
  ) : (
    <SourceEvent key={item.id} item={item} project={params.get("project")!} />
  );
}

// A source observation can belong to the run without belonging to a trace.
function SourceEvent({ item, project }: { item: LoopEventRef; project: string }) {
  const l = useLabels();
  const [raw, show] = useState("");
  const [pending, wait] = useState(false);
  const [error, fail] = useState(false);
  async function load() {
    if (raw) {
      show("");
      return;
    }
    wait(true);
    fail(false);
    try {
      const result = await getTraceEventRaw(item.id, project);
      if (result.event_id !== item.id || result.event.seq !== item.seq || result.event.type !== item.type)
        throw Error("Event mismatch");
      show(JSON.stringify(result.event, null, 2));
    } catch {
      fail(true);
    } finally {
      wait(false);
    }
  }
  return (
    <>
      <button className="mo-ref" aria-expanded={!!raw} disabled={pending} onClick={load}>
        #{item.seq} · {item.type} {pending ? "…" : raw ? "−" : "+"}
      </button>
      {error ? <small>{l("无法核验来源事件", "Could not verify source")}</small> : null}
      {raw ? <code className="mo-json">{raw}</code> : null}
    </>
  );
}

export function AttemptLine({
  item,
  selected,
  choose,
}: {
  item: Interval;
  selected?: Interval;
  choose: (a: Interval) => void;
}) {
  return (
    <button className="mo-attempt" aria-pressed={item.id === selected?.id} onClick={() => choose(item)}>
      <i className={"mo-dot " + tone(item)} />
      <strong>{item.role || item.task}</strong>
      <small>#{item.seq ?? "—"}</small>
      <small>{duration(item.end - item.start)}</small>
    </button>
  );
}

interface Props {
  view: LoopViewProjection;
  evidence: LoopEvidence;
  items: Interval[];
  chosen?: Interval;
  params: URLSearchParams;
  select: (item: Interval) => void;
  tab: string;
  plan: string;
  setPlan: (value: string) => void;
  actual: boolean;
  showActual: (value: boolean) => void;
  cycle: string;
  showCycle: (id: string) => void;
}
export function Review({
  view,
  evidence,
  items,
  chosen,
  params,
  select,
  tab,
  plan,
  setPlan,
  cycle,
  showCycle,
  actual,
  showActual,
}: Props) {
  const l = useLabels();
  const { refs, plans } = evidence;
  const tasks = groups(items);
  const ref = (item?: LoopEventRef) => <EvidenceLink item={item} params={params} />;
  const line = (a: Interval) => <AttemptLine key={a.id} item={a} selected={chosen} choose={select} />;
  function taskLink(id: string) {
    const attempts = tasks.find(([key]) => key === id)?.[1];
    return attempts?.length ? (
      <button key={id} className="mo-link" onClick={() => select(attempts.at(-1)!)}>
        {id}
        <ArrowRight />
      </button>
    ) : (
      <span key={id}>{id}</span>
    );
  }
  if (tab === "recovery") {
    const cases = tasks
      .filter(([, list]) => list.some((a) => a.failed))
      .sort((a, b) => b[1].filter((i) => i.failed).length - a[1].filter((i) => i.failed).length);
    return (
      <section className="mo-report">
        <h3>
          {l("问题复盘", "Recovery review")}{" "}
          <small>
            {cases.length} {l("个任务", "tasks")}
          </small>
        </h3>
        {!cases.length ? <p>{l("没有已配对的失败尝试", "No paired failures")}</p> : null}
        {cases.map(([id, list]) => {
          const failures = list.filter((a) => a.failed);
          const plan = plans.find((p) => p.replaces[id]);
          const last = failures.at(-1)!;
          const recovered = list.find((a) => a.status === "succeeded" && a.seq! > last.seq!);
          return (
            <article key={id}>
              <h4>
                <GitBranch />
                {id}{" "}
                <em className="bad">
                  {failures.length} {l("次失败", "failed")}
                </em>
              </h4>
              {failures.map((a) => (
                <div className="mo-failure" key={a.id}>
                  {line(a)}
                  <div>
                    {refs[a.seq!]?.failure_class || a.status} · {time(a.end)} {ref(refs[a.seq!]?.cause ?? refs[a.seq!])}
                  </div>
                </div>
              ))}
              {recovered ? (
                <>
                  <h5>{l("同一任务后续成功", "Later success on the same task")}</h5>
                  {line(recovered)}
                </>
              ) : null}
              {plan ? (
                <>
                  <h5>
                    <CornerDownRight />
                    {l("原任务已被修订计划替代", "Replaced by admitted revision")}
                  </h5>
                  {ref(plan.replaces[id])} <ArrowRight /> {ref(plan)}
                  {plan.tasks.map((t) => (
                    <div key={t}>
                      <h5>{taskLink(t)}</h5>
                      {items.filter((a) => a.task === t && a.seq! > plan.seq).map(line)}
                    </div>
                  ))}
                </>
              ) : null}
              {!recovered && !plan ? (
                <p>{l("尚未观测到成功重试或明确的替代关系", "No later success or verified replacement")}</p>
              ) : null}
            </article>
          );
        })}
      </section>
    );
  }
  if (tab === "plan") {
    const [i, j] = plan.split(",").map(Number);
    const a = plans[i] ?? plans[0],
      b = plans[j] ?? plans.at(-1);
    const admitted = new Set(b?.tasks);
    const outside = tasks.filter(([id]) => !admitted.has(id)).map(([id]) => id);
    const observed = new Map(tasks);
    const row = (id: string) => {
      const found = observed.get(id) || [];
      const last = found.at(-1);
      return (
        <div key={id} className="mo-plan-task">
          {taskLink(id)}
          <small>
            {last ? (
              <>
                {found.length} {l("次尝试", "attempts")} · {statusText(last.status, l)}
              </>
            ) : (
              l("未观察到尝试", "No observed attempts")
            )}
          </small>
        </div>
      );
    };
    const options = plans.map((p, n) => (
      <option key={p.seq} value={n}>
        #{p.seq} · {p.tasks.length} {l("项", "tasks")}
      </option>
    ));
    return (
      <section className="mo-report">
        <h3>
          {l("计划对比", "Compare admissions")}{" "}
          <small>
            {plans.length} {l("次准入", "admissions")}
          </small>
        </h3>
        <div className="mo-switch">
          <button aria-pressed={!actual} onClick={() => showActual(false)}>
            {l("版本差异", "Revision diff")}
          </button>
          <button aria-pressed={actual} onClick={() => showActual(true)}>
            {l("计划与实际", "Plan vs actual")}
          </button>
        </div>
        <p>
          {l(
            "按准入批次比较。未在后一批中列出的任务仍可能有效。",
            "Each admission can be partial. Omitted tasks may still be active.",
          )}
        </p>
        {actual && b ? (
          <article>
            <div className="mo-switch">
              <select
                aria-label={l("准入批次", "Admission")}
                value={plans.indexOf(b)}
                onChange={(e) => setPlan(plans.indexOf(a) + "," + e.target.value)}
              >
                {options}
              </select>
              {ref(b)}
            </div>
            <p>
              {l(
                "实际记录覆盖本次运行全程。批次外任务可能已在其他批次准入。",
                "Attempts cover the whole run. Other admissions can include tasks outside this batch.",
              )}
            </p>
            <h5>
              {l("本批有尝试", "Observed in this batch")} · {b.tasks.filter((id) => observed.has(id)).length} /{" "}
              {b.tasks.length}
            </h5>
            {b.tasks.map(row)}
            <h5>
              {l("本批以外有尝试", "Observed outside this batch")} · {outside.length}
            </h5>
            {outside.map(row)}
          </article>
        ) : a && b ? (
          <>
            <div className="mo-switch">
              <select
                aria-label="A"
                value={plans.indexOf(a)}
                onChange={(e) => setPlan(e.target.value + "," + plans.indexOf(b))}
              >
                {options}
              </select>
              <button title={l("调换", "Swap")} onClick={() => setPlan(plans.indexOf(b) + "," + plans.indexOf(a))}>
                <GitCompareArrows />
              </button>
              <select
                aria-label="B"
                value={plans.indexOf(b)}
                onChange={(e) => setPlan(plans.indexOf(a) + "," + e.target.value)}
              >
                {options}
              </select>
            </div>
            <div className="mo-pair">
              {[a, b].map((p, n) => (
                <article key={n}>
                  {ref(p)}
                  <p title={p.digest}>
                    {time(ms(p.ts), true)} · {p.digest.slice(0, 9)}
                  </p>
                  {p.tasks.map((id) => (
                    <div key={id} className="mo-plan-task">
                      {taskLink(id)}
                      <small>
                        {(n ? a : b).tasks.includes(id)
                          ? l("共有", "Shared")
                          : n
                            ? l("仅 B", "Only B")
                            : l("仅 A", "Only A")}
                      </small>
                    </div>
                  ))}
                  {Object.entries(p.replaces).map(([id, e]) => (
                    <div key={id}>
                      <h5>
                        {l("替代", "Replaces")} {taskLink(id)}
                      </h5>
                      {ref(e)}
                    </div>
                  ))}
                </article>
              ))}
            </div>
          </>
        ) : (
          <p>{l("无已验证的准入记录", "No verified admissions")}</p>
        )}
      </section>
    );
  }
  if (tab === "conditions") {
    const promise = view.run.promise;
    return (
      <section className="mo-report">
        <h3>
          {l("完成条件", "Conditions")}{" "}
          <small>
            {promise.satisfied} / {promise.chain.length}
          </small>
        </h3>
        <p>
          {promise.source === "generic fallback"
            ? l("使用通用条件，未提供专用完成契约。", "Generic fallback, no custom completion contract.")
            : promise.source}
        </p>
        {evidence.goal.start ? (
          <article>
            <h4>{l("目标运行区间", "Goal interval")}</h4>
            {ref(evidence.goal.start)} <ArrowRight />{" "}
            {evidence.goal.end ? ref(evidence.goal.end) : l("结束未观测", "End unobserved")}
          </article>
        ) : null}
        {promise.chain.map((c) => (
          <article key={c.event}>
            <h4>
              {c.satisfied ? <Check className="good" /> : <CircleDashed />}
              {c.event}
              <small>{time(ms(c.ts), true)}</small>
            </h4>
            {c.satisfied ? (
              <>
                {refs[c.seq!]?.type && refs[c.seq!].type !== c.event ? (
                  <em>{l("通过别名满足", "Matched via alias")}</em>
                ) : null}{" "}
                {ref(refs[c.seq!])}
              </>
            ) : (
              l("等待证据", "Waiting for evidence")
            )}
          </article>
        ))}
      </section>
    );
  }
  if (tab === "cycles") {
    const loops = Object.values(view.loops);
    const affected = (c: (typeof loops)[number]) =>
      c.arc.state === "broken" ||
      ["broken", "diverging"].includes(c.health) ||
      view.faults.some((f) => f.count > 0 && f.owner_loop === c.id);
    const active = loops.find((c) => c.id === cycle) || loops.find(affected) || loops[0];
    return (
      <section className="mo-report">
        <h3>{l("业务循环", "Business loops")}</h3>
        <p>
          {l(
            "以下是历史业务事件统计，可能包含未配对记录，口径与时间线的尝试次数不同。",
            "Historical business counters can include unpaired events and differ from timeline attempts.",
          )}
        </p>
        <div className="mo-switch">
          {loops.map((c) => (
            <button key={c.id} aria-pressed={active === c} onClick={() => showCycle(c.id)}>
              {c.label || c.id}
              {affected(c) ? <em className="bad">! {c.health}</em> : null}
            </button>
          ))}
        </div>
        {view.faults
          .filter((f) => f.count > 0)
          .map((f, i) => (
            <button
              key={i}
              className="mo-fault bad"
              aria-pressed={active?.id === f.owner_loop}
              disabled={!loops.some((c) => c.id === f.owner_loop)}
              onClick={() => showCycle(f.owner_loop)}
            >
              {f.owner_loop} · {f.kind} × {f.count}
              <ArrowRight />
            </button>
          ))}
        {active ? (
          <article>
            <h4>
              {active.label} <em>{active.health}</em>
            </h4>
            <div className="mo-chain">
              {active.shape.map((node, n) => (
                <div key={node}>
                  {n ? <ArrowRight /> : null}
                  <strong>{node}</strong>
                  {Object.entries(active.node_stats?.[node] || {}).map(([k, v]) => (
                    <small key={k}>
                      {k} {v}
                    </small>
                  ))}
                </div>
              ))}
            </div>
            <p>
              ↳ {active.closure_edge.join(" → ")} · {active.arc.label}
            </p>
            {Object.entries({ ...active.counts, ...active.acct }).map(([key, n]) => (
              <div className="mo-kv" key={key}>
                {key}
                <b>{n}</b>
              </div>
            ))}
            {active.members?.map((m, i) => (
              <div className="mo-kv" key={i}>
                {taskLink(m.id)}
                <small>{m.note}</small>
              </div>
            ))}
          </article>
        ) : null}
        <details>
          <summary>{l("回流及辅助指标", "Backflows and companion metrics")}</summary>
          {view.backflows.map((b, i) => (
            <p key={i}>
              {b.from_stage} → {b.to_stage} · {b.kind} × {b.count}
            </p>
          ))}
          {Object.entries({ ...view.companions, pump: view.pump }).map(([k, o]) => (
            <p key={k}>
              {k}　
              {Object.entries(o)
                .map(([name, n]) => name + " " + n)
                .join(" · ")}
            </p>
          ))}
        </details>
      </section>
    );
  }
  return (
    <section className="mo-report">
      <h3>{l("事件关联", "Event links")}</h3>
      <p>{l("仅有时间先后关系时，不推定触发者。", "Order alone does not establish causation.")}</p>
      {!view.subscriber_chains.length ? <p>{l("暂无关联", "No links")}</p> : null}
      {view.subscriber_chains.map((c) => {
        const a = refs[c.seq],
          b = refs[c.result_seq];
        const direct = !!a && b?.cause?.id === a.id;
        return (
          <article key={c.seq}>
            <h4>
              <Link2 />
              {c.subscriber} → {c.result}
              <em>{direct ? l("直接因果", "Direct cause") : l("时序推测", "Temporal only")}</em>
            </h4>
            <div className="mo-chain">
              {a ? ref(a) : c.topic + " #" + c.seq}
              <ArrowRight />
              {b ? ref(b) : "#" + c.result_seq}
            </div>
            {b?.cause && !direct ? (
              <p>
                {l("结果实际引用", "Referenced cause")}　{ref(b.cause)}
              </p>
            ) : null}
          </article>
        );
      })}
    </section>
  );
}
