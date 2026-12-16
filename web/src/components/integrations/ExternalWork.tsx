import { useEffect, useState } from "react";
import { CircleDot, ExternalLink, Layers, RefreshCw, Search, Settings, X } from "lucide-react";
import type { Feature, Snapshot, Task } from "../../api/types";
import {
  api,
  identity,
  providers,
  settingsUrl,
  useIntegrations,
  useTr,
  when,
  type IntegrationState,
  type RemoteItem,
} from "./api";

type Detail = {
  description: string;
  dirty: boolean;
  previous: Record<string, unknown>;
  comments: { id: string; text: string; author: string }[];
  changes: { url: string; repository: string; title: string; branch: string; status: string; number: string }[];
  routes: { id: string; kind: string }[];
  reviewed?: { objective: string; scope: string[]; acceptance: string[]; route: string; reproducer: string };
};
const kinds = ["bugfix", "feat", "group", "triage"];
const itemRef = (item: RemoteItem) => ({ key: item.key, digest: item.digest });
function WorkDetail({
  item,
  state,
  local,
  tasks,
  close,
  onTask,
}: {
  item: RemoteItem;
  state: IntegrationState;
  local: Feature[];
  tasks: Task[];
  close: () => void;
  onTask: (id: string) => void;
}) {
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
    api<Detail>(state.project, { operation: "detail", key: item.key, digest: item.digest })
      .then((result) => {
        if (live) show(result);
      })
      .catch((e) => {
        if (live) {
          fail(String(e));
          void state.reload();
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
      notice(String(result.request_id || result.status || t("已保存", "Saved")));
      refresh((x) => x + 1);
    }
  }
  const linked = tasks.find((task) => task.id === item.link.task_id);
  const children =
    state.data?.items.filter(
      (c) => c.provider === item.provider && c.binding === item.binding && c.parent === item.remote_id,
    ) || [];
  const complete = Boolean(
    !item.partial && item.children?.length && item.children.every((id) => children.some((c) => c.remote_id === id)),
  );
  return (
    <aside className="ix-box ix-stack ix-detail">
      <div className="ix-row">
        <span className="ix-tag">{providers[item.provider]}</span>
        <b>{item.qualified}</b>
        {item.url && (
          <a href={item.url} target="_blank" rel="noreferrer">
            {t("原文", "Original")} <ExternalLink size={13} />
          </a>
        )}
        <button className="ix-end" aria-label={t("关闭", "Close")} onClick={close}>
          <X size={15} />
        </button>
      </div>
      <h3>{item.title}</h3>
      <small>
        {item.identity} · {item.source} · {item.status} · {item.assignee || "—"}
      </small>
      <small>
        {t("来源版本", "Source revision")} {new Date(item.revision).toLocaleString()} · {t("上次同步", "Last sync")}{" "}
        {when(item.observed)}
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
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {!detail && !error && <progress />}
      {detail && (
        <>
          {detail.dirty && (
            <details open>
              <summary>{t("需求已变化，请复核", "Changed since acceptance")}</summary>
              <pre>{JSON.stringify(detail.previous, null, 2)}</pre>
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
                <option key={k}>{k}</option>
              ))}
            </select>
          </label>
          {(children.length > 0 || item.kind === "group") && (
            <div className="ix-box ix-stack">
              <strong>
                {t("外部完成度", "Remote completion")} · {children.filter((c) => c.state === "closed").length} /{" "}
                {children.length}
              </strong>
              {!complete && (
                <small>
                  {t("仅统计当前可见子项，覆盖范围可能不完整。", "Visible children only. Coverage may be partial.")}
                </small>
              )}
              {children.map((c) => (
                <a key={c.key} target="_blank" rel="noreferrer" href={c.url}>
                  {c.qualified} · {c.title} · {c.status}
                </a>
              ))}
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
          <div className="ix-stack">
            <strong>ZaoFu · {t("本地进度", "Local progress")}</strong>
            {linked && (
              <button onClick={() => onTask(linked.id)}>
                {linked.id} · {linked.status}
              </button>
            )}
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
                      {entry.source_revision} · {entry.task_id} {entry.run_id}
                    </small>
                  </p>
                ))}
              </details>
            ) : null}
            {detail.changes.map((c) => (
              <a key={c.url} href={c.url} target="_blank" rel="noreferrer">
                {c.repository} #{c.number} · {c.branch} · {c.status} · {c.title}
              </a>
            ))}
          </div>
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
                  <option value="">—</option>
                  {local.map((f) => (
                    <option value={f.id} key={f.id}>
                      {f.id} · {f.title}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Task
                <select name="task_id" defaultValue={item.link.task_id}>
                  <option value="">—</option>
                  {tasks.map((task) => (
                    <option value={task.id} key={task.id}>
                      {task.id} · {task.title}
                    </option>
                  ))}
                </select>
              </label>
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
                  <input name="title" required />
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
                      "向原工单发送此评论及已验证的提交编号？",
                      "Post this comment and the verified commit to the original issue?",
                    ),
                  )
                )
                  void send("comment", { message: new FormData(e.currentTarget).get("message"), confirmed: true });
              }}
            >
              <textarea name="message" required aria-label={t("交付摘要", "Delivery summary")} />
              <button disabled={state.busy || !linked}>{t("确认并发布", "Review and publish")}</button>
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
      {item.link.request_id && detail.reviewed && !item.link.run_id && !detail.dirty && (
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

export default function ExternalWork({
  project,
  features,
  snapshot,
  writable,
  onSelectTask,
}: {
  project: string;
  features: boolean;
  snapshot: Snapshot | null;
  writable: boolean;
  onSelectTask: (id: string) => void;
}) {
  const t = useTr();
  const state = useIntegrations(project, writable);
  const [selected, select] = useState("");
  const [query, search] = useState("");
  const [source, scope] = useState("");
  const [kind, setKind] = useState("");
  const [status, filter] = useState("open");
  const [tag, label] = useState("");
  const [owner, assign] = useState("");
  const items = state.data?.items || [];
  const bindings = state.data?.bindings || [];
  const local = snapshot?.project.project_id && snapshot.project.project_id !== project ? null : snapshot;
  const tasks = local?.tasks || [];
  const goals = local?.features || [];
  const match = (text: string) => text.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());
  const filtered = items.filter(
    (i) =>
      (!source || source === i.binding) &&
      (!status || i.state === status) &&
      (!kind || kind === i.kind) &&
      (!tag || i.labels.includes(tag)) &&
      (!owner || owner === i.assignee) &&
      match(
        [i.qualified, i.number, i.title, i.url, i.source, i.project?.name, i.link.task_id, i.link.feature_id].join(" "),
      ),
  );
  const groups = new Map<string, RemoteItem[]>();
  if (features)
    for (const row of filtered) {
      if (!row.project?.id || !row.project.name) continue;
      const key = row.binding + "/" + row.project.id;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(row);
    }
  const remote = filtered.filter((i) => !features || i.kind === "feat" || i.kind === "group" || !!i.link.feature_id);
  const detail = filtered.find((i) => i.key === selected);
  const linked = new Set(remote.map((i) => (features ? i.link.feature_id : i.link.task_id)));
  const localRows = (features ? goals : tasks).filter(
    (r) =>
      (!source || source === "local") &&
      !kind &&
      !tag &&
      !owner &&
      !linked.has(r.id) &&
      match(r.id + " " + r.title) &&
      (!status || (status === "closed") === ["done", "cancelled"].includes(r.status)),
  );
  const Icon = features ? Layers : CircleDot;
  const choices = (values: string[]) =>
    Array.from(new Set(values.filter(Boolean))).map((v) => <option key={v}>{v}</option>);
  const stale = bindings.filter((b) => b.status !== "current");
  return (
    <div className="projection-scroll ix ix-work">
      <div className="ix-row">
        <Icon size={20} />
        <h2>{features ? t("功能", "Features") : t("工单", "Issues")}</h2>
        <span className="ix-tag">{remote.length + localRows.length + groups.size}</span>
        <a className="ix-end" href={settingsUrl(project)}>
          <Settings size={15} /> {t("管理来源", "Manage sources")}
        </a>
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
          {t("立即同步", "Sync now")}
        </button>
      </div>
      <div className="ix-row ix-filters">
        <label className="ix-search">
          <Search size={15} />
          <input
            value={query}
            onChange={(e) => search(e.target.value)}
            placeholder={t("编号、标题或链接", "Key, title or URL")}
          />
        </label>
        <select value={source} onChange={(e) => scope(e.target.value)} aria-label={t("来源", "Source")}>
          <option value="">{t("全部来源", "All sources")}</option>
          <option value="local">ZaoFu</option>
          {bindings.map((b) => (
            <option key={b.id} value={b.id}>
              {b.name}
            </option>
          ))}
        </select>
        <select value={status} onChange={(e) => filter(e.target.value)} aria-label={t("状态", "Status")}>
          <option value="">{t("全部状态", "All states")}</option>
          <option value="open">{t("未关闭", "Open")}</option>
          <option value="closed">{t("已关闭", "Closed")}</option>
        </select>
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label={t("类型", "Type")}>
          <option value="">{t("全部类型", "All types")}</option>
          {choices(kinds)}
        </select>
        <select value={tag} onChange={(e) => label(e.target.value)} aria-label={t("标签", "Label")}>
          <option value="">{t("标签", "Label")}</option>
          {choices(items.flatMap((i) => i.labels))}
        </select>
        <select value={owner} onChange={(e) => assign(e.target.value)} aria-label={t("负责人", "Assignee")}>
          <option value="">{t("负责人", "Assignee")}</option>
          {choices(items.map((i) => i.assignee))}
        </select>
      </div>
      {state.error && <p role="alert">{state.error}</p>}
      {(!writable || !bindings.length) && (
        <p className="ix-muted">
          {!writable
            ? t("外部数据需要操作权限。", "Operator access is required for external data.")
            : t("在设置中绑定工单来源后，这里会自动更新。", "Bind a source in Settings for automatic updates.")}
        </p>
      )}
      {stale.map((b) => (
        <p className="ix-muted" key={b.id}>
          {b.name} · {b.status} {b.error}
        </p>
      ))}
      <div className={"ix-list" + (detail ? " ix-split" : "")}>
        <div className="ix-table">
          {Array.from(groups, ([key, children]) => (
            <details key={key} className="ix-box">
              <summary>
                {providers[children[0].provider]} · {children[0].project?.name} ·{" "}
                {children.filter((c) => c.state === "closed").length}/{children.length}
              </summary>
              <small>
                {t("仅统计当前可见的外部工单，覆盖范围可能不完整。", "Visible issues only. Coverage may be partial.")}
              </small>
              {children.map((child) => (
                <button key={child.key} className="ix-work-row" onClick={() => select(child.key)}>
                  <span>{child.qualified}</span>
                  <b>{child.title}</b>
                  <span>{child.status}</span>
                </button>
              ))}
            </details>
          ))}
          {remote.map((row) => (
            <button
              key={row.key}
              className="ix-work-row"
              aria-pressed={row.key === selected}
              onClick={() => select(row.key)}
            >
              <span className="ix-tag">{providers[row.provider]}</span>
              <span>
                <b>{row.title}</b>
                <small>
                  {row.qualified} · {row.kind} · {row.assignee} {row.link.feature_id} {row.link.task_id}
                  {row.project?.name && " · " + row.project.name}
                </small>
              </span>
              <span>
                {row.status}
                <small>
                  {row.link.accepted && row.link.accepted !== row.digest
                    ? t("需要复核", "Needs review")
                    : when(row.observed)}
                </small>
              </span>
            </button>
          ))}
          {localRows.map((row) => (
            <button
              className="ix-work-row"
              key={row.id}
              onClick={() => {
                if (features) location.href = "?" + new URLSearchParams({ project, page: "delivery", feature: row.id });
                else onSelectTask(row.id);
              }}
            >
              <span className="ix-tag">ZaoFu</span>
              <span>
                <b>{row.title}</b>
                <small>{row.id}</small>
              </span>
              <span>{row.status}</span>
            </button>
          ))}
          {!groups.size && !remote.length && !localRows.length && (
            <p className="ix-empty">{t("没有匹配的记录", "No matching items")}</p>
          )}
        </div>
        {detail && (
          <WorkDetail
            key={detail.key + detail.digest}
            item={detail}
            local={goals}
            tasks={tasks}
            close={() => select("")}
            state={state}
            onTask={onSelectTask}
          />
        )}
      </div>
    </div>
  );
}
