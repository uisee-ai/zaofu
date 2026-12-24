import { workDeliveryHref } from "../../app/pageCompatibility";
import { useMemo, useState, type ReactNode } from "react";
import {
  ArrowLeft,
  Boxes,
  CircleDot,
  Columns3,
  GitBranch,
  Layers,
  List,
  ListFilter,
  MessageSquarePlus,
  RefreshCw,
  Route,
  Search,
  Settings2,
  X,
} from "lucide-react";
import type { Snapshot } from "../../api/types";
import { providers, settingsUrl, useIntegrations, useTr, type Binding, type RemoteItem } from "./api";
import { useDeliveryLinks } from "./useDeliveryLinks";
import { WorkDetail } from "./ExternalWork";
import { GoalDetail } from "./WorkEvidence";
import { Counts, kindName, NextStep, StageLabel, stageName } from "./WorkProgress";
import { deliveryFeatureId, initialFilters, matchesWork, stages, workModel, type Filters, type WorkRow } from "./workItemsModel";
import "./workItems.css";

type View = "issues" | "features";
const initialView = {
  filters: initialFilters,
  board: false,
  expanded: false,
  extra: null as boolean | null,
  selected: [] as string[],
  tab: "summary",
};
type ViewState = typeof initialView;
type Props = {
  project: string;
  view: View;
  snapshot: Snapshot | null;
  writable: boolean;
  onOpenPage: (page: View | "chat" | "delivery") => void;
  onSelectTask: (id: string) => void;
  onDiscuss: (context: string) => void;
};

export default function WorkItems({ project, view, snapshot, writable, onOpenPage, onSelectTask, onDiscuss }: Props) {
  const t = useTr();
  const local = snapshot?.project.project_id && snapshot.project.project_id !== project ? null : snapshot;
  // The authenticated membership projection can change when a board event creates a task.
  const state = useIntegrations(project, writable, local?.seq);
  const items = state.data?.items ?? [];
  const bindings = state.data?.bindings ?? [];
  const delivery = useDeliveryLinks(project, local?.tasks, local?.seq);
  const model = useMemo(
    () => workModel(state.data?.items ?? [], local?.features ?? [], delivery.tasks ?? [], local?.archive_tasks, delivery.requests),
    [state.data, local, delivery.tasks, delivery.requests],
  );
  const [views, setViews] = useState(() => {
    const params = new URLSearchParams(window.location.search);
    const key = params.get("work");
    const initial = { issues: initialView, features: initialView, workflows: initialView };
    if (key && params.get("project") === project && params.get("page") === view) {
      initial[view] = { ...initialView, selected: [key], extra: false };
    }
    return initial;
  });
  const [showWorkflows, setShowWorkflows] = useState(false);
  const workflows = showWorkflows && view === "issues";
  const scope = workflows ? "workflows" : view;
  const current = views[scope];
  function update(patch: Partial<ViewState>) {
    setViews((prev) => ({ ...prev, [scope]: { ...prev[scope], ...(patch.selected && { tab: "summary" }), ...patch } }));
  }
  function filter(patch: Partial<Filters>) {
    update({ filters: { ...current.filters, ...patch }, selected: [] });
  }
  const { filters, board, selected, expanded } = current;
  const goals = view === "features";
  const primary = model[scope];
  const secondary = workflows ? [] : goals ? model.candidates : model.standalone;
  const extra = current.extra ?? (!primary.length && secondary.length > 0 && Boolean(state.data || !writable));
  const pool = extra ? secondary : primary;
  const rows = pool.filter((row) => matchesWork(row, filters));
  const selection = pool.find((r) => r.key === selected[0]);
  // Resolve child navigation via the current hierarchy so revoked or moved children disappear.
  let detail = selection;
  for (const key of selected.slice(1)) {
    if (!detail?.children.some((item) => "issue:" + item.key === key)) break;
    detail = model.issues.find((r) => r.key === key);
  }
  function close() {
    update({ selected: selected.slice(0, -1) });
  }
  function openIssue(item: RemoteItem) {
    const key = "issue:" + item.key;
    if (!selected.includes(key)) update({ selected: [...selected, key] });
  }
  const featureId = deliveryFeatureId(detail);
  const linkedGoal = detail?.item?.link.feature_id
    ? model.features.find((r) => r.id === detail?.item?.link.feature_id)
    : undefined;
  function openGoal() {
    if (!linkedGoal) return;
    setViews((prev) => ({
      ...prev,
      features: {
        ...prev.features,
        extra: false,
        selected: [linkedGoal.key],
        filters: matchesWork(linkedGoal, prev.features.filters) ? prev.features.filters : initialFilters,
      },
    }));
    onOpenPage("features");
  }
  const select = (row: WorkRow) => update({ selected: [row.key] });
  const activeFilters = Object.entries(filters).filter(([k, v]) => !["query", "quick"].includes(k) && v).length;
  const attentionCount = primary.filter((r) => r.delivery.attention).length;
  const extraLabel = goals ? t("待纳入功能", "Feature candidates") : t("独立任务", "Standalone tasks");
  const workflowLabel = t("本地工作流", "Local workflows");
  const viewLabel = workflows ? workflowLabel : goals ? t("功能", "Features") : t("工单", "Issues");
  const loading = !workflows && writable && !state.data && !state.error;
  const setup = !workflows && !loading && writable && !state.error && !bindings.length;
  const connect = (
    <a className="wi-connect" href={settingsUrl(project)}>
      <Settings2 size={15} />
      {t("管理来源", "Manage sources")}
    </a>
  );
  const newWork = (
    <button className="ix-primary" onClick={() => onOpenPage("chat")}>
      <MessageSquarePlus size={16} />
      {t("在对话中新建", "New in chat")}
    </button>
  );
  return (
    <div
      className="projection-scroll ix ix-work"
      onKeyDown={(e) => {
        if (e.key === "Escape" && detail && !e.defaultPrevented) close();
      }}
    >
      <header className="wi-head ix-row">
        <Layers size={21} />
        <h2>{t("工作项", "Work items")}</h2>
        <div className="ix-row ix-end">
          {connect}
          <button
            disabled={state.busy || !bindings.some((b) => b.enabled)}
            onClick={() =>
              void Promise.all(
                bindings
                  .filter((b) => b.enabled)
                  .map((b) => state.act({ operation: "refresh", id: b.id, revision: b.revision })),
              )
            }
          >
            <RefreshCw size={14} />
            {t("同步", "Sync")}
          </button>
          {newWork}
        </div>
      </header>
      <div className="wi-tabs">
        <button aria-pressed={!goals && !workflows} onClick={() => { setShowWorkflows(false); onOpenPage("issues"); }}>
          <CircleDot size={15} />
          {t("工单", "Issues")} <span>{model.issues.length}</span>
        </button>
        <button aria-pressed={goals} onClick={() => { setShowWorkflows(false); onOpenPage("features"); }}>
          <Boxes size={16} />
          {t("功能", "Features")} <span>{model.features.length}</span>
        </button>
        <button aria-pressed={workflows} onClick={() => { setShowWorkflows(true); if (goals) onOpenPage("issues"); }}>
          <GitBranch size={15} />
          {workflowLabel} <span>{model.workflows.length}</span>
        </button>
        <button onClick={() => onOpenPage("delivery")}>
          <Route size={15} />{t("全部交付", "All deliveries")}
        </button>
      </div>
      {state.error && (
        <p role="alert">
          {state.error} <button onClick={() => void state.reload()}>{t("重试", "Retry")}</button>
        </p>
      )}
      {delivery.partial && (
        <small>
          {t(
            "部分任务关联暂不可用，进度仅包含可见记录。",
            "Some task links are unavailable. Progress covers visible records only.",
          )}
        </small>
      )}
      {!writable && (
        <p className="ix-muted">{t("外部数据需要操作权限。", "Operator access is required for external data.")}</p>
      )}
      {bindings
        .filter((b) => b.status !== "current")
        .map((b) => (
          <p className="ix-muted" key={b.id}>
            {b.name} · {b.status} {b.error}
          </p>
        ))}
      {loading && <progress aria-label={t("读取工作项", "Loading work items")} />}
      <div className="wi-tools ix-row">
        <div className="wi-quick">
          {[
            ["", t("全部", "All")],
            ["attention", t("待我处理", "Needs attention")],
            ["ready", t("未开始", "Not started")],
            ["active", t("执行中", "In progress")],
            ["review", t("待评审", "Review")],
            ["closed", t("已结束", "Closed")],
          ].map(([id, label]) => (
            <button
              key={id}
              aria-pressed={!extra && filters.quick === id}
              onClick={() =>
                extra
                  ? update({ extra: false, selected: [], filters: { ...initialFilters, quick: id } })
                  : filter({ quick: id })
              }
            >
              {label}
              {id === "attention" && attentionCount > 0 && <span className="wi-attention">{attentionCount}</span>}
            </button>
          ))}
          {(secondary.length > 0 || extra) && (
            <button aria-pressed={extra} onClick={() => update({ extra: true, selected: [], filters: initialFilters })}>
              {extraLabel} · {secondary.length}
            </button>
          )}
        </div>
        <div className="wi-switch ix-end">
          <button
            aria-pressed={!board}
            aria-label={t("列表", "List")}
            title={t("列表", "List")}
            onClick={() => update({ board: false })}
          >
            <List size={16} />
          </button>
          <button
            aria-pressed={board}
            aria-label={t("看板", "Board")}
            title={t("看板", "Board")}
            onClick={() => update({ board: true })}
          >
            <Columns3 size={16} />
          </button>
        </div>
      </div>
      <div className="ix-row wi-searchbar">
        <label className="ix-search">
          <Search size={16} />
          <input
            type="search"
            value={filters.query}
            onChange={(e) => filter({ query: e.target.value })}
            aria-label={t("搜索工作项", "Search work items")}
            placeholder={t("编号、标题或链接", "Key, title or URL")}
          />
        </label>
        <button
          aria-expanded={expanded}
          aria-pressed={expanded || !!activeFilters}
          onClick={() => update({ expanded: !expanded })}
        >
          <ListFilter size={15} />
          {t("筛选", "Filters")}
          {activeFilters ? " · " + activeFilters : ""}
        </button>
        {(activeFilters > 0 || filters.query || filters.quick) && (
          <button onClick={() => filter(initialFilters)}>
            <X size={14} />
            {t("清空", "Clear")}
          </button>
        )}
        <small aria-live="polite">
          {extra ? extraLabel : viewLabel} · {rows.length}
        </small>
      </div>
      {expanded && (
        <FilterFields
          filters={filters}
          filter={filter}
          bindings={bindings}
          items={items}
          local={workflows || (extra && !goals)}
          goals={goals}
          pool={pool}
        />
      )}
      {workflows && <small className="wi-hint">
        {t("包含当前项目未关联工单或功能的工作流主任务，含归档记录。",
          "Active and archived workflow tasks in this project without an issue or feature link.")}
      </small>}
      {setup && pool.length > 0 && (
        <small className="wi-hint">
          {t("在设置中绑定工单来源后，这里会自动更新。", "Bind a source in Settings for automatic updates.")}
        </small>
      )}
      {goals && extra && (
        <small className="wi-hint">
          {t(
            "增强需求与外部父项可关联或采纳为功能。外部项目仅用于查看分组。",
            "Link or adopt an enhancement or parent. External projects only group issues.",
          )}
        </small>
      )}
      <div className={"wi-panes" + (detail ? " wi-open" : "")}>
        <div className="wi-results">
          {rows.length > 0 ? (
            <Rows rows={rows} board={board} selected={selection?.key} select={select} />
          ) : (
            !loading && (
              <div className="wi-empty">
                <div>
                  <Layers size={26} />
                </div>
                <h3>
                  {pool.length
                    ? t("没有匹配的记录", "No matching items")
                    : workflows ? t("暂无本地工作流任务", "No local workflow tasks yet")
                    : goals
                      ? t("暂无功能", "No features yet")
                      : t("暂无工单", "No issues yet")}
                </h3>
                {!pool.length && !goals && !workflows && !extra && <p>
                  {t("工单仅统计外部来源。可在「本地工作流」查看项目内发起的任务。",
                    "Issues count external records only. Find project tasks under Local workflows.")}
                </p>}
                {pool.length ? (
                  <button onClick={() => filter(initialFilters)}>{t("清除筛选", "Reset filters")}</button>
                ) : setup ? (
                  <>
                    <p>
                      {t(
                        "在设置中绑定 GitHub、GitLab、Linear 或 Jira，工单将自动同步到此项目。",
                        "Connect GitHub, GitLab, Linear or Jira in Settings to sync issues into this project.",
                      )}
                    </p>
                    <a href={settingsUrl(project)}>{t("绑定工单来源", "Connect a source")} →</a>
                  </>
                ) : (
                  goals && (
                    <p>
                      {t(
                        "先从工单选择增强需求，再关联或采纳为功能。",
                        "Open an enhancement to link it or adopt it as a feature.",
                      )}
                    </p>
                  )
                )}
              </div>
            )
          )}
        </div>
        {detail && (
          <div className="wi-reader" key={detail.key}>
            {selected.length > 1 && (
              <button className="wi-back" onClick={close}>
                <ArrowLeft size={15} />
                {t("返回上一级", "Back to parent")}
              </button>
            )}
            {featureId && (
              <a className="wi-delivery-link" href={workDeliveryHref(project, featureId)}>
                <Route size={15} />{t("交付详情", "Delivery details")}
                <span>{featureId}</span>
              </a>
            )}
            {detail.item ? (
              <WorkDetail
                key={detail.item.digest}
                openGoal={linkedGoal ? openGoal : undefined}
                tab={current.tab}
                setTab={(tab) => update({ tab })}
                row={detail}
                project={project}
                item={detail.item}
                state={state}
                local={local?.features ?? []}
                tasks={model.allTasks}
                close={close}
                onTask={onSelectTask}
                onDiscuss={onDiscuss}
                openIssue={openIssue}
              />
            ) : (
              <GoalDetail
                row={detail}
                project={project}
                close={close}
                onTask={onSelectTask}
                onDiscuss={onDiscuss}
                openIssue={openIssue}
              />
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function FilterFields({
  filters,
  filter,
  items,
  bindings,
  local,
  goals,
  pool,
}: {
  filters: Filters;
  filter: (value: Partial<Filters>) => void;
  items: RemoteItem[];
  bindings: Binding[];
  local: boolean;
  goals: boolean;
  pool: WorkRow[];
}) {
  const t = useTr();
  function field(key: keyof Filters, label: string, options: ReactNode) {
    return (
      <label>
        {label}
        <select aria-label={label} value={filters[key]} onChange={(e) => filter({ [key]: e.target.value })}>
          <option value="">{t("全部", "All")}</option>
          {options}
        </select>
      </label>
    );
  }
  const values = (options: string[]) =>
    Array.from(new Set(options.filter(Boolean)))
      .sort()
      .map((x) => <option key={x}>{x}</option>);
  return (
    <div className="wi-filters">
      {!local &&
        field(
          "source",
          t("来源", "Source"),
          <>
            {goals && <option value="local">ZaoFu</option>}
            {bindings.map((b) => (
              <option value={b.id} key={b.id}>
                {b.name}
              </option>
            ))}
          </>,
        )}
      {!local &&
        field(
          "kind",
          t("类型", "Type"),
          ["bugfix", "feat", "group", "triage"].map((k) => (
            <option value={k} key={k}>
              {kindName(k, t)}
            </option>
          )),
        )}
      {field(
        "stage",
        t("交付阶段", "Delivery stage"),
        stages.map((s) => (
          <option key={s} value={s}>
            {stageName(s, t)}
          </option>
        )),
      )}
      {field(
        "owner",
        t("负责人", "Assignee"),
        values(
          local
            ? pool.flatMap((r) => r.tasks.map((task) => task.assigned_to))
            : items.flatMap((i) => [i.assignee, i.link.agent_id || ""]),
        ),
      )}
      {!local && field("tag", t("标签", "Label"), values(items.flatMap((i) => i.labels)))}
      {field(
        "status",
        t("状态", "Status"),
        <>
          <option value="open">{t("未关闭", "Open")}</option>
          <option value="closed">{t("已关闭", "Closed")}</option>
        </>,
      )}
    </div>
  );
}

function Rows({
  rows,
  board,
  selected,
  select,
}: {
  rows: WorkRow[];
  board: boolean;
  selected?: string;
  select: (row: WorkRow) => void;
}) {
  const t = useTr();
  function render(row: WorkRow) {
    const { item, delivery } = row;
    const group = row.type === "goal" || row.type === "project";
    return (
      <button key={row.key} className="ix-work-row" aria-pressed={row.key === selected} onClick={() => select(row)}>
        <span className="wi-title">
          <b>{row.title}</b>
          <small>
            {row.id}
            {item?.assignee && " · " + item.assignee}
            {item?.link.agent_id && " · " + item.link.agent_id}
            {item?.link.feature_id && " · " + item.link.feature_id}
          </small>
        </span>
        <span className="wi-source">
          {item ? (
            <>
              <span data-kind={item.kind}>{kindName(item.kind, t)}</span>
              <small>
                {providers[item.provider]} · {item.status}
              </small>
            </>
          ) : row.type === "project" ? (
            t("外部项目", "External project")
          ) : (
            <>
              <span>ZaoFu</span>
              <small>{row.goal?.status || row.tasks[0]?.status}</small>
            </>
          )}
        </span>
        {!board && <StageLabel stage={delivery.stage} />}
        <span className="wi-status">
          <NextStep delivery={delivery} />
          {group || row.children.length > 0 ? (
            <Counts row={row} />
          ) : delivery.reason ? (
            <small>{delivery.reason}</small>
          ) : (
            item?.link.route && <small>{item.link.route}</small>
          )}
        </span>
      </button>
    );
  }
  if (board)
    return (
      <div className="wi-board">
        {stages.map((stage) => {
          const members = rows.filter((r) => r.delivery.stage === stage);
          return (
            members.length > 0 && (
              <section key={stage}>
                <h3>
                  <StageLabel stage={stage} />
                  <small>{members.length}</small>
                </h3>
                {members.map(render)}
              </section>
            )
          );
        })}
      </div>
    );
  return (
    <div className="wi-table">
      <div className="wi-columns" aria-hidden="true">
        <span>{t("标题", "Title")}</span>
        <span>{t("类型 / 来源", "Type / source")}</span>
        <span>{t("交付阶段", "Delivery stage")}</span>
        <span>{t("当前状态", "Current status")}</span>
      </div>
      {rows.map(render)}
    </div>
  );
}
