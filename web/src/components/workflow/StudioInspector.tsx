import { useRef, useState } from "react";
import {
  Activity,
  ArrowLeftRight,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Copy,
  Focus,
  GitBranch,
  History,
  Repeat2,
  X,
} from "lucide-react";
import { traceFromLoop } from "../../lib/monitoringLinks";
import { clock, describe, elapsed, kindLabel, pairFor, type Pair, type Selection } from "./StudioViews";
import { Mark } from "./StudioCanvas";
import {
  bad,
  difference,
  done,
  short,
  stageName,
  statusText,
  unique,
  versionLabel,
  type Studio,
  type Dependencies,
  type StudioTask,
  type PlanHistory,
  type Translator,
  type Operation,
} from "./studioModel";
import "./studioInspector.css";

export type Tab = "detail" | "log" | "source";
interface Props {
  project: string;
  request: string;
  view: string;
  model: Studio;
  current: StudioTask;
  links: Dependencies;
  selection: Selection;
  tab: Tab;
  t: Translator;
  early: boolean;
  pair?: Pair;
  history?: PlanHistory;
  loading: boolean;
  limited: boolean;
  compare: boolean;
  width: number;
  resize: (n: number) => void;
  close: () => void;
  switchTab: (tab: Tab) => void;
  choose: (s: Selection, log?: boolean) => void;
  focus: () => void;
  step: (n: number) => void;
  evidence: (id: string) => void;
  showPlan: (i: number) => void;
  toggle: () => void;
}
export function StudioInspector(props: Props) {
  const { model, selection, current: task, links, t, tab, history, early, choose, compare, switchTab, evidence } = props;
  const { id, tries } = task;
  const count = tries.length || (props.loading ? "…" : props.limited ? "—" : 0);
  const drag = useRef<{ start: number; w: number }>();
  const [copied, copy] = useState("");
  const chosen = tries.find((x) => x.id === selection.attempt);
  const ops = chosen
    ? chosen.operation
      ? [chosen.operation]
      : []
    : task.ops.filter((o) => selection.stage === undefined || o.stage === selection.stage);
  const up = links.up.get(id) || [],
    down = links.down.get(id) || [];
  const versions = history?.versions || [],
    { a, b } = pairFor(versions, props.pair);
  const before = versions[a]?.tasks.get(id),
    after = versions[b]?.tasks.get(id),
    kind = difference(before, after);
  const version = versions.findIndex(
    (v, i) => v.tasks.has(id) && v.tasks.get(id)?.seq === versions[versions.length - 1].tasks.get(id)?.seq,
  );
  const created = history?.created.get(id);
  const failedAttempts = tries.filter((x) => bad(x.status));
  const latestFailure = failedAttempts.at(-1);
  const revisions = links.revisions.get(id) || [];
  const active = ["in_progress", "running"].includes(task.status);
  const [review, reviewTask] = useState("");
  const drawer = useRef<HTMLDialogElement>(null);
  const prior = model.tasks.get(review);
  const failures = prior?.tries.filter((a) => bad(a.status)) || [];
  const last = failures.at(-1);
  const finished = [...task.events].reverse().find((e) => e.type === "task.done");
  const close = () => drawer.current?.close();
  const go = (s: Selection, log = false) => {
    close();
    choose(s, log);
  };
  const loop = new URLSearchParams({
    project: props.project,
    page: "behavior-loop",
    request: props.request,
    expected_run: model.run,
    task: id,
    workflow_section: compare ? "plan" : "graph",
    workflow_graph: props.view,
    workflow_node: "task:" + id,
  });
  if (chosen?.last) loop.set("replay", "attempt-seq:" + chosen.last.seq);
  const trace = new URLSearchParams(traceFromLoop(props.project, model.run, loop, id, loop.get("replay") || ""));
  trace.set("trace_id", model.run);
  const span = chosen || latestFailure || tries[tries.length - 1];
  if (span?.span) trace.set("span_id", span.span);
  else if (span?.last) trace.set("from_attempt_event", span.last.id);
  function ref(eventId: string, label = "") {
    const e = model.byId.get(eventId) || history?.events.get(eventId);
    return (
      e && (
        <button className="ws-ref" title={e.type} onClick={() => evidence(eventId)}>
          {label} #{e.seq}
          <ArrowUpRight />
        </button>
      )
    );
  }
  function receipt(seq?: number) {
    const e = task.events.find((x) => x.seq === seq);
    return e && ref(e.id);
  }
  function relations(ids: string[], direction: string) {
    if (!ids.length) return null;
    return (
      <div className="ws-related" role="group" aria-label={direction}>
        <div className="ws-direction">{direction} · {ids.length}</div>
        {ids.map((key) => {
          const other = model.tasks.get(key)!;
          const status = statusText(other.status, t);
          return (
            <button
              className="ws-rel"
              key={key}
              title={other.name}
              aria-label={`${direction} · ${short(key)} · ${status} · ${other.name}`}
              onClick={() => choose({ task: key })}
            >
              <Mark status={other.status} />
              <code>{short(key)}</code>
              <small>{status}</small>
              <ChevronRight />
              <span>{other.name}</span>
            </button>
          );
        })}
      </div>
    );
  }
  function environment(rows: Operation[]) {
    const val = (key: "model" | "backend") => unique(rows.map((o) => o[key]).filter(Boolean)).join(" · ") || "—";
    const known = rows.filter((o) => o.tokens !== null);
    return (
      <dl>
        <dt>Harness</dt>
        <dd>{val("backend")}</dd>
        <dt>{t("模型", "Model")}</dt>
        <dd>{val("model")}</dd>
        <dt>Tokens</dt>
        <dd>
          {known.length
            ? known.reduce((n, x) => n + (x.tokens || 0), 0).toLocaleString() +
              (known.length < rows.length ? t("（部分）", " (partial)") : "")
            : t("无归属数据", "Unattributed")}
        </dd>
      </dl>
    );
  }
  const operations = (
    <section>
      <div className="ws-between">
        <b>
          {selection.stage ? stageName(selection.stage, t) : t("执行操作", "Operations")} · {ops.length}
        </b>
        {(chosen || selection.stage !== undefined) && (
          <button onClick={() => choose({ task: id }, true)}>{t("清除筛选", "Clear")} ×</button>
        )}
      </div>
      {chosen && !chosen.operation && <p>{t("未找到能证明归属的操作结束事件。", "No matching operation receipt.")}</p>}
      {ops.map((o) => (
        <details key={o.id}>
          <summary>
            <i data-bad={bad(o.status)} />
            {stageName(o.stage, t)}
            <span>{o.role}</span>
            {elapsed(o.start && o.end ? o.end - o.start : 0)}
          </summary>
          <p>
            {statusText(o.status, t)} · {o.reason || o.id}
          </p>
          {ref(o.first, t("开始", "Start"))} {ref(o.last, t("结束", "End"))}
        </details>
      ))}
      {environment(ops)}
    </section>
  );
  const points = task.events.filter(
    (e) => !/(heartbeat|observed|worker\.state|shadow|\.sent|\.delivery_claimed)/.test(e.type),
  );
  const resize = (n: number) => props.resize(Math.max(310, Math.min(n, 540, window.innerWidth * 0.46)));
  return (
    <aside className="ws-inspector" data-testid="studio-inspector" style={props.width ? { width: props.width } : undefined}>
      <div
        role="separator"
        aria-orientation="vertical"
        tabIndex={0}
        className="ws-resize"
        aria-label={t("调整检查器宽度", "Resize inspector")}
        onDoubleClick={() => props.resize(0)}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { start: e.clientX, w: e.currentTarget.parentElement!.offsetWidth };
        }}
        onPointerMove={(e) => {
          if (drag.current) resize(drag.current.w + drag.current.start - e.clientX);
        }}
        onLostPointerCapture={() => {
          drag.current = undefined;
        }}
        onKeyDown={(e) => {
          if (["ArrowLeft", "ArrowRight"].includes(e.key))
            resize(e.currentTarget.parentElement!.offsetWidth + (e.key === "ArrowLeft" ? 16 : -16));
        }}
      />
      <header>
        <div className="ws-between ws-identity">
          <button
            title={id}
            aria-label={t("复制任务编号", "Copy task ID") + " " + id}
            onClick={() =>
              void navigator.clipboard
                ?.writeText(id)
                .then(() => {
                  copy(id);
                  setTimeout(() => copy(""), 1300);
                })
                .catch(() => copy(""))
            }
          >
            <code>{copied === id ? t("已复制", "Copied") : short(id)}</code>
            <Copy />
          </button>
          <span className="ws-state" data-active={active}>
            <Mark status={task.status} />
            {statusText(task.status, t)}
          </span>
          <span>
            <button title={t("上一任务", "Previous task")} onClick={() => props.step(-1)}>
              <ChevronUp />
            </button>
            <button title={t("下一任务", "Next task")} onClick={() => props.step(1)}>
              <ChevronDown />
            </button>
            <button title={t("关闭检查器", "Close inspector")} onClick={props.close}>
              <X />
            </button>
          </span>
        </div>
        <h3 key={id} title={task.name}>{task.name}</h3>
        <nav>
          {(["detail", "log", "source"] as const).map((k, i) => (
            <button key={k} data-testid={"studio-" + k} aria-pressed={tab === k} onClick={() => switchTab(k)}>
              {
                [compare ? t("变更详情", "Changes") : t("详情", "Details"), t("执行记录", "Attempts"), t("证据", "Evidence")][
                  i
                ]
              }
              {i === 1 && <small>{count}</small>}
            </button>
          ))}
        </nav>
      </header>
      <div className="ws-inside" key={[id, tab, selection.stage, selection.attempt, compare, a, b].join(":")}>
        {tab === "detail" && (
          <>
            {compare && versions.length > 1 && (
              <section>
                <div className="ws-between">
                  <b>{t("计划变化", "Plan changes")}</b>
                  <span data-kind={kind}>{kindLabel(kind, t)}</span>
                </div>
                {[before, after].map((p, i) => (
                  <div className="ws-side" key={i}>
                    <small>
                      {i ? "B" : "A"}　{versionLabel(versions, i ? b : a, t)}
                    </small>
                    <p>{describe(p, kind, t)}</p>
                    {(kind === "reopen" || kind === "contract") && <p>{p?.contract?.behavior}</p>}
                    {receipt(p?.seq)}
                  </div>
                ))}
                {before?.contract && after?.contract && before.contract.version !== after.contract.version && (
                  <details>
                    <summary>{t("范围与验证命令", "Scope and verification")}</summary>
                    <pre>
                      {[
                        ...after.contract.scope.filter((x) => !before.contract!.scope.includes(x)).map((x) => "+ " + x),
                        ...before.contract.scope.filter((x) => !after.contract!.scope.includes(x)).map((x) => "- " + x),
                        "A  " + before.contract.verification,
                        "B  " + after.contract.verification,
                      ].join("\n")}
                    </pre>
                  </details>
                )}
              </section>
            )}
            {latestFailure && (
              <div className="ws-failure-history">
                <History />
                {t(`历史失败 · ${failedAttempts.length} 次`, `Past failures · ${failedAttempts.length}`)}
                {latestFailure.last && ref(latestFailure.last.id, t("最近", "Latest"))}
              </div>
            )}
            {revisions.map((key) => {
              const source = task.supersedes.includes(key),
                total = model.tasks.get(key)?.tries.filter((a) => bad(a.status)).length;
              return (
                <div className="ws-revision" key={key}>
                  <button onClick={() => choose({ task: key })}>
                    <GitBranch />
                    {source ? t("修订自", "Revises") : t("修订为", "Revised as")} <code>{short(key)}</code>
                    <ArrowUpRight />
                  </button>
                  {source && !!total && (
                    <div className="ws-between">
                      <small>{t("原任务失败 ", "Original failed ") + total + t(" 次", " times")}</small>
                      <button
                        data-testid="studio-recovery"
                        onClick={() => {
                          reviewTask(key);
                          drawer.current?.showModal();
                        }}
                      >
                        {t("查看复盘", "Review recovery")}
                      </button>
                    </div>
                  )}
                </div>
              );
            })}
            <section>
              <dl>
                <dt>{t("执行角色", "Roles")}</dt>
                <dd>{unique(task.ops.map((o) => o.role).filter(Boolean)).join(" · ") || "—"}</dd>
                <dt>{t("开始", "Start")}</dt>
                <dd>{clock(tries[0]?.start || task.start, true)}</dd>
                <dt>{t("尝试累计", "Attempt time")}</dt>
                <dd>{elapsed(tries.reduce((sum, x) => sum + Math.max(0, x.end - x.start), 0))}</dd>
                <dt>{t("任务尝试", "Attempts")}</dt>
                <dd>
                  <button onClick={() => switchTab("log")}>
                    {count}
                    <span className="ws-dots">
                      {tries.map((x) => (
                        <i key={x.id} data-bad={bad(x.status)} data-done={done(x.status)} title={statusText(x.status, t)} />
                      ))}
                    </span>
                    <ChevronRight />
                  </button>
                </dd>
                {!compare && version >= 0 && (
                  <>
                    <dt>{t("执行计划", "Plan")}</dt>
                    <dd>
                      <button className="ws-accent" onClick={() => props.showPlan(version)}>
                        {versionLabel(versions, version, t)}
                        <ArrowUpRight />
                      </button>
                    </dd>
                  </>
                )}
              </dl>
            </section>
            <section>
              <div className="ws-between">
                <b>
                  {early ? t("创建时依赖", "At creation") : t("任务依赖", "Dependencies")} · {up.length + down.length}
                </b>
                <button onClick={props.focus}>
                  <Focus />
                  {t("聚焦", "Focus")}
                </button>
              </div>
              {created && (created.up.some((x) => !task.up.includes(x)) || task.up.some((x) => !created.up.includes(x))) && (
                <div className="ws-switch">
                  <div className="ws-between">
                    {t("上游变化", "Upstream changed")}
                    <button onClick={props.toggle}>
                      <ArrowLeftRight />
                      {early ? t("看当前快照", "Current") : t("看创建时", "At creation")}
                    </button>
                  </div>
                  <p>
                    {created.up
                      .filter((x) => !task.up.includes(x))
                      .map(short)
                      .join(", ") || "—"}{" "}
                    →{" "}
                    {task.up
                      .filter((x) => !created.up.includes(x))
                      .map(short)
                      .join(", ") || "—"}
                  </p>
                  {receipt(created.created)} <small>{t("创建记录 → 当前快照", "Creation → current snapshot")}</small>
                </div>
              )}
              {relations(up, t("上游", "Upstream"))}
              {relations(down, t("下游", "Downstream"))}
            </section>
            {operations}
          </>
        )}
        {tab === "log" && (
          <>
            {selection.stage !== undefined && operations}
            <section>
              <b>
                {t("任务尝试", "Attempts")} · {count}
              </b>
              {tries.map((x, i) => (
                <div className="ws-entry" key={x.id} data-selected={chosen === x}>
                  <button onClick={() => choose({ task: id, attempt: x.id }, true)}>
                    <Mark status={x.status} />#{i + 1}
                    <span>{x.operation?.role || "—"}</span>
                    {elapsed(x.end - x.start)}
                  </button>
                  <div className="ws-between">
                    <code>
                      {clock(x.start)} – {clock(x.end)}
                    </code>
                    {x.last && ref(x.last.id)}
                  </div>
                </div>
              ))}
            </section>
            {selection.stage === undefined && operations}
          </>
        )}
        {tab === "source" && (
          <>
            <section>
              <b>{t("任务来源", "Task source")}</b>
              <p>{id}</p>
              <p>{task.name}</p>
              {versions
                .filter((v, i) => v.ids.includes(id) || v.tasks.get(id)?.seq !== versions[i - 1]?.tasks.get(id)?.seq)
                .map((v) => (
                  <div key={v.id}>{ref(v.id, t("计划接纳", "Admission"))}</div>
                ))}
            </section>
            <section>
              <b>
                {t("相关事件", "Events")} · {points.length}
              </b>
              {points
                .slice()
                .reverse()
                .map((e) => (
                  <button key={e.id} className="ws-proof" onClick={() => evidence(e.id)}>
                    {e.type}
                    <code>
                      #{e.seq} · {clock(Date.parse(e.ts))}
                    </code>
                  </button>
                ))}
            </section>
          </>
        )}
      </div>
      <dialog ref={drawer} className="ws-dialog ws-recovery" aria-modal="true" onClose={() => reviewTask("")}>
        <div className="ws-between">
          <h3>{t("失败与恢复", "Failure and recovery")}</h3>
          <button onClick={close} title={t("关闭", "Close")}>
            <X />
          </button>
        </div>
        {prior && (
          <div className="ws-inside">
            <div className="ws-side">
              <button onClick={() => go({ task: review })}>
                <code>
                  {short(review)} → {short(id)}
                </code>
                <ArrowUpRight />
              </button>
              <dl>
                <dt>{t("最后失败", "Last failure")}</dt>
                <dd>{clock(last?.end || 0, true)}</dd>
                <dt>{t("修订完成", "Completed")}</dt>
                <dd>{clock(task.end, true)}</dd>
                <dt>{t("间隔", "Elapsed")}</dt>
                <dd>{elapsed(last?.end ? task.end - last.end : 0)}</dd>
              </dl>
            </div>
            <section>
              <b>
                {t("失败记录", "Failed attempts")} · {failures.length}
              </b>
              {failures.map((x, i) => (
                <div className="ws-entry" key={x.id}>
                  <button onClick={() => go({ task: review, attempt: x.id }, true)}>
                    <Mark status={x.status} />#{i + 1}
                    <span>{x.operation?.role || "—"}</span>
                    {elapsed(x.end - x.start)}
                  </button>
                  <div className="ws-between">
                    <code>
                      {clock(x.start)} – {clock(x.end)}
                    </code>
                    {x.last && (
                      <button
                        className="ws-ref"
                        onClick={() => {
                          close();
                          evidence(x.last!.id);
                        }}
                      >
                        #{x.last.seq}
                        <ArrowUpRight />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </section>
            <section>
              <b>
                {t("修订任务", "Revision")} · {short(id)}
              </b>
              <p>{task.name}</p>
              <div className="ws-between">
                <button onClick={() => go({ task: id }, true)}>
                  <Mark status={task.status} />
                  {statusText(task.status, t)}
                </button>
                {finished && (
                  <button
                    className="ws-ref"
                    onClick={() => {
                      close();
                      evidence(finished.id);
                    }}
                  >
                    {t("完成事件", "Completion")} #{finished.seq}
                    <ArrowUpRight />
                  </button>
                )}
              </div>
            </section>
          </div>
        )}
      </dialog>
      <footer>
        <a href={"?" + loop}>
          <Repeat2 />
          {t("在 Loop 复盘", "Open Loop")}
        </a>
        <a href={"?" + trace}>
          <Activity />
          {chosen?.span ? t("追踪本次尝试", "Trace attempt") : t("查看追踪", "View trace")}
        </a>
      </footer>
    </aside>
  );
}
