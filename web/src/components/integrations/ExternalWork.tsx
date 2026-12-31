import { useEffect, useState } from "react";
import { LoadingStatus } from "../common/LoadingStatus";
import { ExecutionHistory } from "./ExecutionHistory";
import { Counts, kindName } from "./WorkProgress";
import { DetailHeader, IssueLinks, TaskLinks, WorkEvidence, type DetailProps } from "./WorkEvidence";
import type { Feature, Task } from "../../api/types";
import { api, identity, useTr, when, type IntegrationState, type RemoteItem } from "./api";

type Detail = {
  agents?: string[];
  description: string;
  dirty: boolean;
  previous: Record<string, unknown>;
  comments: { id: string; text: string; author: string }[];
  changes: { url: string; repository: string; title: string; branch: string; status: string; number: string }[];
  routes: { id: string; kind: string }[];
  reviewed?: {
    agent_id?: string;
    objective: string;
    scope: string[];
    acceptance: string[];
    route: string;
    reproducer: string;
  };
};
const kinds = ["bugfix", "feat", "group", "triage"];
const itemRef = (item: RemoteItem) => ({ key: item.key, digest: item.digest });
export function WorkDetail({
  item,
  state,
  local,
  tasks,
  tab,
  setTab,
  ...props
}: DetailProps & {
  item: RemoteItem;
  state: IntegrationState;
  local: Feature[];
  tasks: Task[];
  tab: string;
  setTab: (value: string) => void;
}) {
  const { row, openIssue, onTask } = props;
  const t = useTr();
  const [detail, show] = useState<Detail>();
  const [error, fail] = useState("");
  const [tick, refresh] = useState(0);
  const [message, notice] = useState("");
  const [action, selectAction] = useState("prepare");
  const hosts =
    state.data?.connections
      .filter((a) => a.capabilities.includes("changes"))
      .flatMap((a) => a.resources.map((r) => ({ account: a, resource: r, key: a.id + "/" + r.id }))) || [];
  const rule = state.data?.rules.find((r) => r.key === item.key);
  const access = state.data?.connections.map((a) => [a.id, a.revision, a.status].join("/")).join(",");
  useEffect(() => {
    let live = true;
    show(undefined);
    fail("");
    queueMicrotask(async () => {
      if (!live) return;
      try {
        const result = await api<Detail>(state.project, { operation: "detail", key: item.key, digest: item.digest });
        if (live) show(result);
      } catch (e) {
        if (live) {
          fail(String(e));
          void state.reload();
        }
      }
    });
    return () => {
      live = false;
    };
  }, [item.key, item.digest, item.binding, item.freshness, access, state.project, state.reload, tick]);
  async function send(operation: string, extra: object) {
    notice("");
    const result = await state.act<Record<string, unknown>>({ operation, ...itemRef(item), ...extra });
    if (result) {
      // The current Work Items projection supersedes transient startup receipts.
      if (operation !== "review") notice(String(result.request_id || result.status || t("已保存", "Saved")));
      refresh((x) => x + 1);
    }
  }
  const linked = tasks.find((task) => task.id === item.link.task_id);
  const { task_ids: ids, verified_count: verified = 0, scope_conflict: conflict, agent_id: agent = "" } = item.link;
  const retryStart =
    item.link.request_id &&
    item.link.accepted === item.digest &&
    !ids?.length &&
    item.freshness === "current" &&
    detail?.reviewed &&
    !detail.dirty &&
    (detail.reviewed.agent_id || "") === agent &&
    item.link.runtime_start?.failure_event_id;
  const binding = state.data?.bindings.find((b) => b.id === item.binding);
  const canComment = state.data?.connections.some(
    (a) => a.id === binding?.connection && a.capabilities.includes("comment"),
  );
  const ready = ids ? !conflict && ids.length > 0 && verified === ids.length : !!linked;
  const [includeChildren, include] = useState(false);
  const executionTasks = includeChildren ? row.tasks : (row.directTasks ?? row.tasks);
  const children = row.children;
  const complete = Boolean(!row.partial && item.children?.length);
  return (
    <aside className="ix-box ix-stack ix-detail" aria-label={row.title}>
      <DetailHeader {...props} />
      {row.delivery.signal === "startFailed" && (
        <div className="ix-row" role="alert">
          <span>
            {t("审批已保留", "Approval saved")} · {item.link.request_id}
          </span>
          <span>{retryStart
            ? t("请项目负责人处理启动故障后重试原请求。", "Project owner should resolve the startup failure and retry the original request.")
            : t("暂时无法重试，请项目负责人刷新并核对原请求。", "Retry unavailable. Project owner should refresh and review the original request.")}</span>
          {retryStart && (
            <button
              type="button"
              className="ix-primary"
              disabled={state.busy}
              onClick={() => {
                if (confirm(t("使用已批准的原请求重试启动？", "Retry startup with the original approval?")))
                  void send("review", { request_id: item.link.request_id, confirmed: true, retry_start: retryStart });
              }}
            >
              {t("重试原请求", "Retry original request")}
            </button>
          )}
        </div>
      )}
      <div className="wi-tabs wi-detail-tabs">
        {[
          ["summary", t("概述", "Overview")],
          ["execution", t("执行记录", "Execution")],
          ["evidence", t("变更与验收", "Changes & evidence")],
        ].map(([id, label]) => (
          <button key={id} aria-pressed={tab === id} onClick={() => setTab(id)}>
            {label}
          </button>
        ))}
      </div>
      {tab === "summary" && (
        <>
          <small>
            {item.identity} · {item.source} · {item.status} · {item.assignee || "—"}
          </small>
          <small>
            {t("来源版本", "Source revision")} {new Date(item.revision).toLocaleString(t("zh-CN", "en-US"))} ·{" "}
            {t("上次同步", "Last sync")} {when(item.observed)}
          </small>
          {item.labels.length > 0 && (
            <div className="ix-row">
              {item.labels.map((name) => (
                <span key={name} className="ix-tag">
                  {name}
                </span>
              ))}
            </div>
          )}
        </>
      )}
      {ids && ids.length > 0 && (
        <div className="ix-row wi-counts">
          <span>
            {t("本工单已验证", "Verified for this issue")} {verified}/{ids.length}
          </span>
          <progress max={ids.length} value={verified} />
        </div>
      )}
      {conflict && (
        <p role="alert">
          {t("任务归属或版本冲突，请复核后再回写。", "Resolve task identity or revision conflicts before reporting.")}
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {!detail && !error && <LoadingStatus />}
      {detail && (
        <>
          {tab === "summary" && (
            <>
              {detail.dirty && !item.link.closure_confirmed && (
                <details open={!item.link.delivery_reviewed}>
                  <summary>
                    {item.link.delivery_reviewed
                      ? t("当前版本已复核，仅用于交付", "Reviewed for delivery only")
                      : t("来源已变化，请复核", "Changed since acceptance")}
                  </summary>
                  <pre>{JSON.stringify(detail.previous, null, 2)}</pre>
                  {item.provider === "gitlab" &&
                    item.link.run_id &&
                    item.link.accepted &&
                    ready &&
                    !item.link.delivery_reviewed && (
                      <button
                        disabled={state.busy || item.freshness !== "current"}
                        onClick={() => {
                          if (
                            confirm(
                              t(
                                "已核对原需求和当前工单，仅确认此次交付？此操作保留原验收版本，不会重新派发任务或写入 GitLab。",
                                "Confirm this delivery after comparing the original and current issue? The original acceptance stays intact. No task starts or GitLab writes will occur.",
                              ),
                            )
                          ) {
                            void send("review-delivery", {
                              accepted: item.link.accepted,
                              scope_version: item.link.scope_version,
                              confirmed: true,
                            });
                          }
                        }}
                      >
                        {t("复核交付版本", "Review delivery revision")}
                      </button>
                    )}
                </details>
              )}
              <pre>{detail.description || t("暂无描述", "No description")}</pre>
              <label>
                {t("分类", "Classification")} · {item.reason}
                <select
                  value={item.kind}
                  disabled={state.busy}
                  onChange={(e) => void send("override", { kind: e.target.value })}
                >
                  {kinds.map((k) => (
                    <option value={k} key={k}>
                      {kindName(k, t)}
                    </option>
                  ))}
                </select>
              </label>
              {item.link.run_id
                ? agent && (
                    <small>
                      {t("本地负责人", "Local owner")} · {agent}
                    </small>
                  )
                : (!!detail.agents?.length || agent) && (
                    <form
                      className="ix-stack"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void send("assign", {
                          agent_id: new FormData(e.currentTarget).get("agent_id"),
                          previous: agent,
                        });
                      }}
                    >
                      <strong>{t("本地负责人", "Local owner")}</strong>
                      <div className="ix-row wi-assign">
                        <select
                          key={agent}
                          name="agent_id"
                          defaultValue={agent}
                          aria-label={t("负责 Agent", "Responsible agent")}
                        >
                          <option value="">{t("未分配", "Unassigned")}</option>
                          {agent && !detail.agents?.includes(agent) && (
                            <option disabled value={agent}>
                              {agent}
                            </option>
                          )}
                          {detail.agents?.map((id) => (
                            <option key={id} value={id}>
                              {id}
                            </option>
                          ))}
                        </select>
                        <button disabled={state.busy}>{t("保存分配", "Save assignment")}</button>
                      </div>
                      <small>
                        {t(
                          "只保存负责人。执行需另行批准，具体任务由工作流调度。",
                          "Saves ownership only. Execution requires approval. The workflow assigns tasks.",
                        )}
                      </small>
                    </form>
                  )}
              {(children.length > 0 || item.kind === "group") && (
                <div className="ix-box ix-stack">
                  <strong>{t("子工单进度（含下级）", "Sub-issue progress, including descendants")}</strong>
                  <Counts row={row} />
                  {!complete && (
                    <small>
                      {t("仅统计当前可见子项，覆盖范围可能不完整。", "Visible children only. Coverage may be partial.")}
                    </small>
                  )}
                  <IssueLinks items={children} openIssue={openIssue} />
                </div>
              )}
              <details>
                <summary>
                  {t("可见评论", "Visible comments")} · {detail.comments.length}
                </summary>
                {detail.comments.map((c) => (
                  <div key={c.id}>
                    <b>{c.author}</b>
                    <pre>{c.text}</pre>
                  </div>
                ))}
              </details>
            </>
          )}
          {tab === "execution" && (
            <div className="ix-stack">
              {children.length > 0 && (
                <label className="ix-inline">
                  <input type="checkbox" checked={includeChildren} onChange={(e) => include(e.target.checked)} />
                  {t("包含所有子工单", "Include all sub-issues")}
                </label>
              )}
              <TaskLinks tasks={executionTasks} onTask={onTask} />
              {ids
                ?.filter((id) => !executionTasks.some((task) => task.id === id))
                .map((id) => (
                  <button key={id} onClick={() => onTask(id)}>
                    {t("查看任务", "View task")} · {id}
                  </button>
                ))}
              <ExecutionHistory project={state.project} tasks={executionTasks} />
              {item.link.feature_id && (
                <small>
                  {item.link.feature_id} · {local.find((f) => f.id === item.link.feature_id)?.status || "—"}
                </small>
              )}
              {item.link.request_id && (
                <a
                  href={
                    "?" +
                    new URLSearchParams({ project: state.project, page: "workflows", request: item.link.request_id })
                  }
                >
                  {item.link.request_id}
                </a>
              )}
              {item.link.run_id && <small>Run · {item.link.run_id}</small>}
              {item.link.history?.length ? (
                <details>
                  <summary>{t("历史工作流", "Previous workflows")}</summary>
                  {item.link.history.map((entry, index) => (
                    <p key={index}>
                      <a
                        href={
                          "?" +
                          new URLSearchParams({ project: state.project, page: "workflows", request: entry.request_id })
                        }
                      >
                        {entry.request_id}
                      </a>
                      <small>
                        {entry.source_revision} · {entry.run_id}
                      </small>
                      {(entry.task_ids ?? [entry.task_id]).filter(Boolean).map((id) => (
                        <button key={id} onClick={() => onTask(id)}>
                          {id}
                        </button>
                      ))}
                    </p>
                  ))}
                </details>
              ) : null}
              {!item.link.request_id && !item.link.run_id && !executionTasks.length && (
                <small>
                  {t("暂无执行记录。可在概述中准备工作流。", "No execution yet. Prepare a workflow in Overview.")}
                </small>
              )}
            </div>
          )}
          {tab === "evidence" && (
            <>
              <strong>PR / MR · {detail.changes.length}</strong>
              {detail.changes.map((c) => (
                <a key={c.url} href={c.url} target="_blank" rel="noreferrer">
                  {c.repository} #{c.number} · {c.branch} · {c.status} · {c.title}
                </a>
              ))}
              {detail.reviewed && (
                <div className="ix-stack">
                  <strong>{t("已核对的需求", "Reviewed scope")}</strong>
                  <p>{detail.reviewed.objective}</p>
                  <small>{detail.reviewed.scope.join(", ")}</small>
                  <strong>{t("验收条件", "Acceptance criteria")}</strong>
                  <ul>
                    {detail.reviewed.acceptance.map((line, i) => (
                      <li key={i}>{line}</li>
                    ))}
                  </ul>
                </div>
              )}
              <WorkEvidence tasks={row.directTasks ?? row.tasks} project={state.project} />
            </>
          )}
          <div className="ix-stack" hidden={tab !== "summary"}>
            <details>
              <summary>{t("关联已有工作或采纳需求", "Link work or adopt feature")}</summary>
              <form
                className="ix-stack"
                onSubmit={(e) => {
                  e.preventDefault();
                  const data = new FormData(e.currentTarget);
                  void send("link", Object.fromEntries(data));
                }}
              >
                <label>
                  Feature
                  <select name="feature_id" defaultValue={item.link.feature_id}>
                    {item.link.feature_id && !local.some((f) => f.id === item.link.feature_id) && (
                      <option value={item.link.feature_id}>{item.link.feature_id}</option>
                    )}
                    <option value="">—</option>
                    {local.map((f) => (
                      <option value={f.id} key={f.id}>
                        {f.id} · {f.title}
                      </option>
                    ))}
                  </select>
                </label>
                {(!item.link.run_id || item.link.task_id) && (
                  <label>
                    {t("手动关联已有任务", "Link existing task manually")}
                    <select name="task_id" defaultValue={item.link.task_id}>
                      {item.link.task_id && !linked && <option value={item.link.task_id}>{item.link.task_id}</option>}
                      <option value="">—</option>
                      {tasks.map((task) => (
                        <option value={task.id} key={task.id}>
                          {task.id} · {task.title}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <button disabled={state.busy}>{t("保存关联", "Save links")}</button>
              </form>
              {["feat", "group"].includes(item.kind) && !item.link.feature_id && (
                <form
                  className="ix-stack"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const title = new FormData(e.currentTarget).get("title");
                    void send("link", { title, adopt: true, reviewed: true });
                  }}
                >
                  <label>
                    {t("新功能标题", "New feature title")}
                    <input name="title" required defaultValue={item.title} />
                  </label>
                  <button disabled={state.busy}>{t("采纳为本地功能", "Adopt as local feature")}</button>
                </form>
              )}
              {hosts.length > 0 && (
                <form
                  className="ix-stack"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const values = new FormData(e.currentTarget);
                    const entry = hosts.find((h) => h.key === values.get("host"));
                    if (entry)
                      void send("associate", {
                        connection: entry.account.id,
                        resource: entry.resource.id,
                        number: values.get("number"),
                      });
                  }}
                >
                  <label>
                    {t("代码仓库", "Repository")}
                    <select name="host">
                      {hosts.map((h) => (
                        <option key={h.key} value={h.key}>
                          {identity(h.account)} · {h.resource.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    PR / MR #<input type="number" min={1} name="number" required />
                  </label>
                  <button disabled={state.busy}>{t("关联变更", "Link change")}</button>
                </form>
              )}
            </details>
            <details>
              <summary>{t("准备工作流", "Prepare workflow")}</summary>
              <Handoff item={item} detail={detail} busy={state.busy} send={send} />
            </details>
            <details>
              <summary>{t("交付评论", "Delivery comment")}</summary>
              <form
                className="ix-stack"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (
                    confirm(
                      t(
                        "向原工单发送此评论及全部已验证的提交编号？",
                        "Post this comment and all verified commits to the original issue?",
                      ),
                    )
                  )
                    void send("comment", {
                      scope_version: item.link.scope_version,
                      message: new FormData(e.currentTarget).get("message"),
                      confirmed: true,
                    });
                }}
              >
                <textarea name="message" required aria-label={t("交付摘要", "Delivery summary")} />
                {!canComment && (
                  <small>{t("需在集成设置中授权评论。", "Enable comments in integration settings.")}</small>
                )}
                <button
                  disabled={state.busy || !canComment || !ready || (detail.dirty && !item.link.delivery_reviewed)}
                >
                  {t("确认并发布", "Review and publish")}
                </button>
              </form>
            </details>
            <details>
              <summary>{t("一次性自动化", "One-time automation")}</summary>
              {rule && (
                <div className="ix-row">
                  {rule.label} → {rule.action} · {rule.status}
                  <button onClick={() => void send("rule", { revision: rule.revision, revoke: true })}>
                    {t("撤销", "Revoke")}
                  </button>
                </div>
              )}
              {!rule && (
                <form
                  className="ix-stack"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    const payload = {
                      ...Object.fromEntries(new FormData(e.currentTarget)),
                      operation: "rule",
                      ...itemRef(item),
                    };
                    const result = await state.act<{ preview: string; label: string; item: string; action: string }>(
                      payload,
                    );
                    if (
                      result &&
                      confirm(
                        result.item +
                          " · " +
                          result.label +
                          " → " +
                          result.action +
                          "\n" +
                          t("确认仅对该工单授权一次？", "Authorize once for this issue?"),
                      )
                    )
                      await send("rule", { ...payload, preview: result.preview, confirmed: true });
                  }}
                >
                  <small>
                    {t(
                      "仅在新增指定标签时触发一次。启动需预先准备，回写需关联已验证交付。",
                      "Runs once on a new label. Start requires preparation. Writeback requires verified delivery.",
                    )}
                  </small>
                  <label>
                    {t("触发标签", "Trigger label")}
                    <input required name="label" placeholder="zf-ready" />
                  </label>
                  <label>
                    {t("动作", "Action")}
                    <select name="action" value={action} onChange={(e) => selectAction(e.target.value)}>
                      {["prepare", "start", "comment", "close"].map((a) => (
                        <option key={a}>{a}</option>
                      ))}
                    </select>
                  </label>
                  {action === "prepare" && <ReviewFields item={item} detail={detail} />}
                  {action === "comment" && (
                    <label>
                      {t("评论", "Comment")}
                      <textarea name="message" required />
                    </label>
                  )}
                  {action === "close" && (
                    <label>
                      {t("目标状态或转换 ID（Jira / Linear）", "Transition or status ID (Jira / Linear)")}
                      <input name="transition" />
                    </label>
                  )}
                  <button disabled={state.busy}>{t("预览规则", "Preview rule")}</button>
                </form>
              )}
            </details>
          </div>
        </>
      )}
    </aside>
  );
}

function ReviewFields({ item, detail }: { item: RemoteItem; detail: Detail }) {
  const t = useTr();
  const routes = detail.routes.filter((r) => item.kind !== "bugfix" || r.kind === "issue");
  if (item.kind === "triage") return <p role="alert">{t("请先确认工单分类", "Review classification first")}</p>;
  if (!routes.length)
    return (
      <p role="alert">
        {t("项目缺少可用工作流", "No eligible workflow configured")} ·{" "}
        {item.kind === "bugfix" ? "IssueFlow" : "IssueFlow / PrdFlow"}
      </p>
    );
  return (
    <>
      <label>
        {t("流程", "Route")}
        <select name="route" required>
          {routes.map((r) => (
            <option key={r.id} value={r.id}>
              {r.id}
            </option>
          ))}
        </select>
      </label>
      <label>
        {t("审核后的目标", "Reviewed objective")}
        <textarea name="objective" required />
      </label>
      <label>
        {t("项目内范围（每行一项）", "Project scope (one per line)")}
        <textarea name="scope" required />
      </label>
      {item.kind === "bugfix" && (
        <label>
          {t("已核对的复现步骤", "Reviewed reproduction steps")}
          <textarea name="reproducer" required />
        </label>
      )}
      <label>
        {t("验收条件（每行一项）", "Acceptance criteria (one per line)")}
        <textarea name="acceptance" required />
      </label>
    </>
  );
}

function Handoff({
  item,
  detail,
  busy,
  send,
}: {
  item: RemoteItem;
  detail: Detail;
  busy: boolean;
  send: (op: string, extra: object) => Promise<void>;
}) {
  const t = useTr();
  const blocked = item.kind === "triage" || !detail.routes.some((r) => item.kind !== "bugfix" || r.kind === "issue");
  return (
    <form
      className="ix-stack"
      onSubmit={(e) => {
        e.preventDefault();
        void send("prepare", { ...Object.fromEntries(new FormData(e.currentTarget)), reviewed: true });
      }}
    >
      <ReviewFields item={item} detail={detail} />
      <button disabled={busy || blocked}>{t("确认内容并准备请求", "Prepare reviewed request")}</button>
      {detail.reviewed && (
        <div className="ix-box ix-stack">
          <strong>
            {t("已保存的请求", "Saved request")} · {detail.reviewed.route}
          </strong>
          <div>{detail.reviewed.objective}</div>
          <small>
            {t("范围", "Scope")} · {detail.reviewed.scope.join(", ")}
          </small>
          {detail.reviewed.reproducer && <pre>{detail.reviewed.reproducer}</pre>}
          <ul>
            {detail.reviewed.acceptance.map((criterion, i) => (
              <li key={i}>{criterion}</li>
            ))}
          </ul>
        </div>
      )}
      {detail.reviewed && (detail.reviewed.agent_id || "") !== (item.link.agent_id || "") && (
        <small>{t("负责人已更改，请重新准备请求。", "Owner changed. Prepare the request again.")}</small>
      )}
      {item.link.request_id &&
        detail.reviewed &&
        !item.link.run_id &&
        !detail.dirty &&
        (detail.reviewed.agent_id || "") === (item.link.agent_id || "") && (
          <button
            type="button"
            className="ix-primary"
            disabled={busy || blocked}
            onClick={() => {
              if (confirm(t("核对已保存的请求并提交工作流执行？", "Submit the saved request for execution?")))
                void send("review", { request_id: item.link.request_id, confirmed: true });
            }}
          >
            {t("批准执行已准备的请求", "Approve saved request")}
          </button>
        )}
    </form>
  );
}
