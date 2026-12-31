import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Blocks, ChartGantt, GitCompare, GitFork, ListChecks, ListTree, PanelRightOpen, RefreshCw, X } from "lucide-react";
import type { RecentEvent } from "../../api/types";
import { getTraceEventRaw } from "../../api/client";
import { useUiPreferences } from "../../app/UiPreferences";
import { useWorkflowGraph } from "./useWorkflowGraph";
import { useStudioEvidence } from "./useStudioEvidence";
import type { Observations } from "./workflowIndexModel";
import type { StudioGraph } from "./sdlcGraphModel";
import { buildStudio, dependencies, initialTask, short, stageName, statusText, type Translator } from "./studioModel";
import { StudioCanvas, type CanvasState } from "./StudioCanvas";
import { StudioInspector, type Tab } from "./StudioInspector";
import {
  Matrix,
  PlanDiff,
  Timeline,
  elapsed,
  useRevealSelection,
  type Pair,
  type Range,
  type Selection,
} from "./StudioViews";
import "./workflowStudio.css";

interface Props {
  project: string;
  request: string;
  taskCanvas?: StudioGraph;
  awaitingDetail?: boolean;
  previewExpired?: boolean;
  run: string;
  revision: number;
  digest: string;
  root: string;
  observed: Observations;
  count: (n: number) => void;
  recent: RecentEvent[];
  live: string;
  plan: boolean;
  phase: string;
  reloadDetail: (force: boolean) => Promise<void>;
  switchPlan: (value: boolean) => void;
  legacy: () => void;
  children: ReactNode;
}
function useText(): Translator {
  const { language } = useUiPreferences();
  return useCallback<Translator>((cn, en) => (language === "zh-CN" ? cn : en), [language]);
}
export default function WorkflowStudio(props: Props) {
  const t = useText();
  const { project, request, revision, run, digest, recent, live } = props;
  const { graph, error, refresh } = useWorkflowGraph(project, request, revision + ":" + digest, 0, recent, live, true);
  const verified = !props.awaitingDetail && graph && "timeline" in graph && Array.isArray(graph.timeline) && Array.isArray(graph.versions)
    && graph.scope.project_id === project && graph.scope.request_id === request && graph.scope.run_id === run && !graph.scope.historical
    && graph.scope.revision === revision && graph.scope.proposal_digest === digest ? graph : null;
  // A graph can arrive after the header read during a handoff. Recheck the
  // request rather than inferring the run phase from a task or worker.
  const { phase, reloadDetail } = props;
  const executing = verified?.scope.activity?.phase === "running";
  useEffect(() => {
    if (phase === "waiting" && executing) void reloadDetail(false);
  }, [phase, executing, reloadDetail]);
  const [planTab, planView] = useState<PlanTab>(props.plan ? "proposal" : "diff");
  useEffect(() => {
    if (props.plan && !verified) planView("proposal");
  }, [props.plan, verified]);
  const initial = !props.previewExpired && !props.plan && !error && (!graph || props.awaitingDetail) ? props.taskCanvas : undefined;
  const visible = verified || initial;
  if (!visible && !props.plan) {
    return (
      <div className="ws-studio ws-message" role="status">
        {props.previewExpired && !error && (!graph || props.awaitingDetail)
          ? t("任务快照已过期，正在核对最新执行图。", "Task snapshot expired. Checking the current graph.")
          : error || graph
            ? t("无法核对运行图，请重试或查看结构图。", "Cannot verify this run. Retry or inspect the structure.")
            : t("正在加载执行画布…", "Loading execution graph…")}
        <button onClick={() => void refresh()}>
          <RefreshCw />
          {t("刷新", "Refresh")}
        </button>
        <button onClick={props.legacy}>{t("结构与角色", "Structure and roles")}</button>
      </div>
    );
  }
  // The proposal belongs to this request revision. Keep its scroll container,
  // focus and open sections intact when graph-dependent controls become available.
  const proposal = props.plan && (!verified || planTab === "proposal");
  return <div className={proposal ? "ws-studio ws-pane" : "ws-studio"} data-testid={verified ? "workflow-studio" : undefined}>
    {visible ? <Board {...props} snapshot={!!initial} graph={visible} error={error} refresh={() => void refresh()}
      planTab={planTab} planView={planView} /> : (
      <div className="ws-control" role="status">
        {error || graph ? <>
          {t("执行图无法核实，暂不能对比版本或查看覆盖情况。", "Cannot verify the graph. Compare and coverage are unavailable.")}
          <button onClick={() => void refresh()}><RefreshCw />{t("重试", "Retry")}</button>
        </> : <span className="ws-progress">{t("正在加载版本对比和验收覆盖…", "Loading comparison and coverage…")}</span>}
      </div>
    )}
    {proposal && <div className="ws-scroll ws-proposal">{props.children}</div>}
  </div>;
}

const subviews = ["studio", "stages", "attempts"] as const;
type View = (typeof subviews)[number];
type PlanTab = "diff" | "proposal" | "coverage";
function Board(p: Props & {
  snapshot: boolean; graph: StudioGraph; error: string; refresh: () => void;
  planTab: PlanTab; planView: (tab: PlanTab) => void;
}) {
  const { graph, project, root, plan, planTab, planView } = p;
  const t = useText();
  const { trace, history, pending, retry } = useStudioEvidence(project, root, graph);
  const reading = p.snapshot || p.awaitingDetail;
  const model = useMemo(
    () => buildStudio(graph, root, p.observed, trace.spans, trace.endings),
    [graph, root, p.observed, trace],
  );
  useEffect(() => {
    p.count(graph.nodes.filter((n) => n.kind === "task").length);
    return () => p.count(0);
  }, [graph.nodes, p.count]);
  const params = new URLSearchParams(location.search);
  const [view, show] = useState<View>(() => subviews.find((x) => x === params.get("graph")) || "studio");
  const [selected, select] = useState<Selection>(() => ({ task: (params.get("node") || "").replace(/^task:/, "") }));
  const [panel, setPanel] = useState(() => innerWidth > 810);
  const [tab, switchTab] = useState<Tab>("detail");
  const [planDetail, changeDetail] = useState<Tab>("detail");
  const [size, resize] = useState(0);
  const [camera, setCamera] = useState<CanvasState>({ focus: false, mini: false, filter: "", early: false });
  const [range, changeRange] = useState<Range>();
  const [pair, compare] = useState<Pair>();
  const [popup, open] = useState("");
  const [raw, setRaw] = useState<RecentEvent>();
  const [failed, setFailed] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const current = model.tasks.get(selected.task) || initialTask(model);
  const task = current?.id || "";
  const selection = selected.task === task ? selected : { task };
  const currentView = plan ? planTab : view;
  const scroll = useRevealSelection(task, currentView);
  const canCompare = !!history && model.list.every((x) => history.created.has(x.id));
  const early = canCompare && camera.early;
  const links = useMemo(() => dependencies(model, history, early), [model, history, early]);
  const versions = history?.versions || [];
  const change = (patch: Partial<CanvasState>) => setCamera((c) => ({ ...c, ...patch }));
  const evidence = (id: string) => {
    setRaw(undefined);
    setFailed(false);
    open(id);
  };
  const showInspector = panel && (!plan || planTab === "diff");
  const choose = useCallback((s: Selection, log = false, reveal = true) => {
    select(s);
    if (reveal) setPanel(true);
    switchTab(log ? "log" : "detail");
    changeDetail("detail");
  }, []);
  const pick = useCallback((id: string, reveal?: boolean) => choose({ task: id }, false, reveal), [choose]);
  const order =
    view === "attempts" && !plan
      ? model.list.slice().sort((a, b) => (a.tries[0]?.start || Infinity) - (b.tries[0]?.start || Infinity))
      : model.list;
  const step = (n: number) => {
    if (order.length) choose({ task: order[(order.indexOf(current) + order.length + n) % order.length].id });
  };
  useEffect(() => {
    if (!task || p.awaitingDetail) return;
    const url = new URL(location.href);
    if (url.searchParams.get("request") !== p.request) return;
    url.searchParams.set("graph", view);
    url.searchParams.set("node", "task:" + task);
    window.history.replaceState(window.history.state, "", url);
  }, [p.request, task, view, plan, p.awaitingDetail]);
  useEffect(() => {
    const media = matchMedia("(max-width:810px)");
    const handle = () => setPanel(!media.matches);
    media.addEventListener("change", handle);
    return () => media.removeEventListener("change", handle);
  }, []);
  useEffect(() => {
    if (!popup) return;
    dialog.current?.showModal();
    if (popup === "operations") return;
    let current = true;
    const event = model.byId.get(popup) || history?.events.get(popup);
    if (!event) {
      setFailed(true);
      return;
    }
    void getTraceEventRaw(popup, project)
      .then(({ event: e }) => {
        if (!current) return;
        if (e.id === popup && e.seq === event.seq && e.type === event.type) setRaw(e);
        else setFailed(true);
      })
      .catch(() => {
        if (current) setFailed(true);
      });
    return () => {
      current = false;
    };
  }, [popup, project]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (
        currentView === "proposal" ||
        popup ||
        document.querySelector("dialog[open]") ||
        e.defaultPrevented ||
        e.ctrlKey ||
        e.metaKey ||
        e.altKey ||
        e.isComposing ||
        (e.target as HTMLElement).closest("input,select,textarea,dialog,[contenteditable]") ||
        document.querySelector(".workflow-review-drawer")
      )
        return;
      if (e.key === "i" || e.key === "I") setPanel((x) => !x);
      if (e.key === "Escape" && showInspector && innerWidth <= 810) setPanel(false);
      if (e.key === "ArrowUp" || e.key === "ArrowDown") {
        e.preventDefault();
        step(e.key === "ArrowUp" ? -1 : 1);
      }
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  });
  const common = { model, current, selection, choose, t, loading: reading || trace.loading, limited: trace.limited };
  const choosePair = (next: Pair) => {
    compare(next);
    changeDetail("detail");
  };
  const openPlan = (i: number) => {
    if (versions.length > 1) choosePair({ a: versions[Math.max(i - 1, 0)].seq, b: versions[i || versions.length - 1].seq });
    planView("diff");
    p.switchPlan(true);
  };
  const toggle = () => {
    change({ early: !early, viewport: undefined });
    show("studio");
    p.switchPlan(false);
  };
  const controls = plan ? (
    <>
      <button aria-pressed={planTab === "diff"} onClick={() => planView("diff")}>
        <GitCompare />
        {t("版本对比", "Compare")}
      </button>
      <button aria-pressed={planTab === "proposal"} onClick={() => planView("proposal")}>
        <ListTree />
        {t("执行方案", "Proposal")}
      </button>
      <button aria-pressed={planTab === "coverage"} onClick={() => planView("coverage")}>
        <ListChecks />
        {t("验收覆盖", "Coverage")}
      </button>
    </>
  ) : (
    subviews.map((k, i) => {
      const Icon = [GitFork, Blocks, ChartGantt][i];
      return (
        <button key={k} data-testid={"studio-" + k} aria-pressed={view === k} disabled={p.snapshot && i !== 0} onClick={() => show(k)}>
          <Icon />
          {[t("任务依赖", "Dependencies"), t("阶段视图", "Stages"), t("时间线", "Timeline")][i]}
        </button>
      );
    })
  );
  const toolbar = (
    <div className="ws-control">
      <div className="ws-seg">{controls}</div>
      <div className="ws-control-end">
        {(reading || trace.loading || pending) && (
          <span className="ws-progress" role="status" title={t("补充尝试与计划记录", "Loading attempts and plans")}>
            {t("补充记录中", "Loading evidence")}
          </span>
        )}
        {p.error || trace.limited || history?.incomplete ? (
          <button
            onClick={() => {
              retry();
              p.refresh();
            }}
            title={t("数据不完整，重试", "Incomplete data, retry")}
          >
            <RefreshCw />
            {t("数据不完整，重试", "Partial data · retry")}
          </button>
        ) : null}
        {currentView !== "studio" && current && (
          <button
            onClick={() => {
              setPanel(true);
              if (plan) planView("diff");
            }}
          >
            <code>{short(task)}</code>
          </button>
        )}
        {!showInspector && current && (!plan || planTab === "diff") && (
          <button onClick={() => setPanel(true)} title={t("打开检查器", "Open inspector")}>
            <PanelRightOpen />
          </button>
        )}
      </div>
    </div>
  );
  if (currentView === "proposal") return toolbar;
  const claims = graph.nodes.filter((n) => n.kind === "claim");
  return (
    <>
      <div className="ws-pane" data-canvas={currentView === "studio"}>
        {toolbar}
        {currentView === "studio" && current ? (
          <StudioCanvas
            model={model}
            links={links}
            current={current}
            pick={pick}
            t={t}
            state={{ ...camera, early }}
            change={change}
            canCompare={canCompare}
          />
        ) : (
          <div className="ws-scroll" ref={scroll} key={currentView}>
            {currentView === "coverage" ? (
              <>
                <div className="ws-line">
                  <h3>{t("验收覆盖", "Coverage")}</h3>
                  {claims.length}
                </div>
                {claims.map((n) => (
                  <div className="ws-claim" key={n.id}>
                    <b>{n.label}</b>
                    <span>{statusText(n.status, t)}</span>
                    {graph.edges
                      .filter((e) => e.source === n.id && e.relation === "implemented_by")
                      .map((e) => {
                        const id = e.target.replace(/^task:/, "");
                        return (
                          model.tasks.has(id) && (
                            <button
                              key={id}
                              onClick={() => {
                                choose({ task: id });
                                show("studio");
                                p.switchPlan(false);
                              }}
                            >
                              {short(id)}
                            </button>
                          )
                        );
                      })}
                  </div>
                ))}
              </>
            ) : !current ? (
              <p className="ws-message">
                {t("尚无任务映射", "No mapped tasks")}{" "}
                <button onClick={p.legacy}>{t("结构与角色", "Structure and roles")}</button>
              </p>
            ) : currentView === "diff" ? (
              pending && !history ? (
                <p className="ws-message">{t("正在核对计划接纳记录…", "Checking admission records…")}</p>
              ) : (
                <PlanDiff {...common} versions={versions} pair={pair} change={choosePair} evidence={evidence} />
              )
            ) : currentView === "stages" ? (
              <Matrix {...common} allOperations={() => open("operations")} />
            ) : (
              <Timeline {...common} range={range} change={changeRange} />
            )}
          </div>
        )}
      </div>
      {showInspector && current && (
        <StudioInspector
          {...common}
          request={p.request}
          project={project}
          early={early}
          view={view}
          links={links}
          width={size}
          resize={resize}
          close={() => setPanel(false)}
          history={history}
          compare={plan}
          pair={pair}
          step={step}
          tab={plan ? planDetail : tab}
          switchTab={plan ? changeDetail : switchTab}
          evidence={evidence}
          toggle={toggle}
          showPlan={openPlan}
          focus={() => {
            change({ focus: !camera.focus || view !== "studio" || plan, filter: "", viewport: undefined });
            show("studio");
            p.switchPlan(false);
            if (innerWidth <= 810) setPanel(false);
          }}
        />
      )}
      {popup && (
        <dialog className="ws-dialog" ref={dialog} aria-modal="true" onClose={() => open("")}>
          <div className="ws-between">
            <h3>
              {popup === "operations"
                ? t("全部操作", "All operations") + " · " + model.ops.length
                : t("事件详情", "Event details")}
            </h3>
            <button title={t("关闭", "Close")} onClick={() => dialog.current?.close()}>
              <X />
            </button>
          </div>
          {popup === "operations" ? (
            model.ops.map((o) => (
              <button className="ws-operation" key={o.id} disabled={!model.byId.has(o.last)} onClick={() => evidence(o.last)}>
                <code>{short(o.task) || "—"}</code>
                <span>{stageName(o.stage, t)}</span>
                <span>{o.role}</span>
                <span>{statusText(o.status, t)}</span>
                {elapsed(o.start ? o.end - o.start : 0)}
              </button>
            ))
          ) : raw ? (
            <pre>{JSON.stringify(raw, null, 2)}</pre>
          ) : failed ? (
            t("无法核对事件", "Event unavailable")
          ) : (
            t("加载中…", "Loading…")
          )}
        </dialog>
      )}
    </>
  );
}
