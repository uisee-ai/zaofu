import { LoadingStatus } from "../common/LoadingStatus";
import { useEffect, useState } from "react";
import { ArrowRight, Check, Link2, Plug, RefreshCw, X } from "lucide-react";
import {
  identity,
  providers,
  useIntegrations,
  useTr,
  when,
  type Binding,
  type Connection,
  type IntegrationState,
  type Provider,
} from "./api";
import { Repositories } from "./Repositories";

function Connect({
  provider,
  existing,
  state,
  done,
  cancel,
}: {
  provider: Provider;
  existing?: Connection;
  state: IntegrationState;
  done: (connection: Connection) => void;
  cancel: () => void;
}) {
  const t = useTr();
  const code = provider === "github" || provider === "gitlab";
  const [auth, setAuth] = useState(existing?.auth || (code ? "token" : "oauth"));
  const [token, setToken] = useState("");
  const [renew, setRenew] = useState(Boolean(existing?.renewable));
  const [installation, setInstallation] = useState(existing?.identity.replace("Installation ", "") || "");
  const [site, setSite] = useState(existing?.site || (provider === "gitlab" ? "https://gitlab.com" : ""));
  const permissions = [
    ...(code
      ? [
          ["git_read", t("读取代码与 Pull", "Read code and pull")],
          ["git_write", t("推送代码", "Push code")],
          ["changes", t("查看 PR / MR", "Read PRs / MRs")],
        ]
      : []),
    ["comment", t("允许审核后的评论", "Reviewed comments")],
    ["close", t("允许审核后的关闭操作", "Reviewed closure")],
  ];
  return (
    <form
      className="ix-box ix-stack"
      onSubmit={async (event) => {
        event.preventDefault();
        const fields = event.currentTarget;
        const form = new FormData(fields);
        const value = await state.act<Connection>({
          operation: "connect",
          provider,
          site,
          token,
          auth,
          installation,
          renew,
          ...Object.fromEntries(
            ["client_id", "client_secret", "private_key", "refresh_token", "redirect_uri"].map((k) => [k, form.get(k)]),
          ),
          connection: existing?.id,
          revision: existing?.revision,
          ...Object.fromEntries(permissions.map(([k]) => [k, form.has(k)])),
        });
        setToken("");
        fields
          .querySelectorAll<HTMLInputElement | HTMLTextAreaElement>("[data-grant]")
          .forEach((field) => (field.value = ""));
        if (value) done(value);
      }}
    >
      <div className="ix-row">
        <strong>{providers[provider]}</strong>
        <button className="ix-end" type="button" onClick={cancel} aria-label={t("取消", "Cancel")}>
          <X size={14} />
        </button>
      </div>
      {(provider === "gitlab" || provider === "jira") && (
        <label>
          {t("服务器", "Server")}
          <input
            required
            type="url"
            value={site}
            onChange={(e) => setSite(e.target.value)}
            placeholder="https://team.atlassian.net"
          />
        </label>
      )}
      {code && (
        <label>
          {t("授权方式", "Grant type")}
          <select
            value={auth}
            onChange={(e) => {
              setAuth(e.target.value);
              setRenew(false);
              setToken("");
            }}
          >
            <option value="token">{t("访问令牌", "Access token")}</option>
            {provider === "github" ? (
              <option value="installation">GitHub App</option>
            ) : (
              <option value="oauth">OAuth</option>
            )}
          </select>
        </label>
      )}
      {auth === "installation" && (
        <label>
          Installation ID
          <input required value={installation} onChange={(e) => setInstallation(e.target.value)} pattern="[0-9]+" />
        </label>
      )}
      {auth !== "token" && (
        <label className="ix-inline">
          <input
            type="checkbox"
            checked={renew}
            onChange={(e) => {
              setRenew(e.target.checked);
              setToken("");
            }}
          />
          {t("自动续期（需要应用凭据）", "Renew automatically with app credentials")}
        </label>
      )}
      {!renew ? (
        <label>
          {provider === "linear" ? "OAuth / Linear API key" : t("访问令牌", "Access token")}
          <input
            type="password"
            autoComplete="new-password"
            required
            value={token}
            onChange={(e) => setToken(e.target.value)}
          />
        </label>
      ) : (
        <>
          <label>
            Client ID
            <input required name="client_id" autoComplete="off" />
          </label>
          {provider === "github" ? (
            <label>
              {t("应用私钥（PEM）", "App private key (PEM)")}
              <textarea data-grant="" name="private_key" spellCheck={false} autoComplete="off" required />
            </label>
          ) : (
            <>
              <label>
                Client secret
                <input data-grant="" name="client_secret" required type="password" autoComplete="new-password" />
              </label>
              <label>
                Refresh token
                <input data-grant="" name="refresh_token" required type="password" autoComplete="new-password" />
              </label>
              {provider === "gitlab" && (
                <label>
                  Redirect URI
                  <input required name="redirect_uri" type="url" />
                </label>
              )}
            </>
          )}
        </>
      )}
      <small>
        {
          {
            github: "GitHub · Issues: read · Contents for Git",
            gitlab: "GitLab · read_api · read_repository / write_repository",
            linear: "Linear · read",
            jira: "Jira Cloud · OAuth 2.0 (3LO) · read:jira-work + read:jira-user",
          }[provider]
        }
      </small>
      <small>
        {t(
          "仅选择需要启用的能力，实际操作仍受平台权限及项目策略约束。",
          "Choose capabilities to enable. Provider and project permissions still apply.",
        )}
      </small>
      <div className="ix-row">
        {permissions.map(([k, name]) => (
          <label className="ix-inline" key={k}>
            <input type="checkbox" name={k} defaultChecked={existing?.capabilities.includes(k)} />
            {name}
          </label>
        ))}
      </div>
      <button className="ix-primary" disabled={state.busy}>
        {t("验证身份并连接", "Verify and connect")} <ArrowRight size={14} />
      </button>
    </form>
  );
}

type Preview = {
  project: string;
  identity: string;
  resource: string;
  sample: { title: string; qualified: string; kind: string; included: boolean }[];
};
function Source({
  state,
  account,
  old,
  close,
}: {
  state: IntegrationState;
  account: Connection;
  old?: Binding;
  close: () => void;
}) {
  const t = useTr();
  const [resource, setResource] = useState(old?.resource || "");
  const [sample, setSample] = useState<Preview>();
  const [suggested, setSuggested] = useState("");
  const [problem, setProblem] = useState("");
  useEffect(() => {
    if (old || !["github", "gitlab"].includes(account.provider)) return;
    let live = true;
    import("./api")
      .then(async ({ api }) => {
        const result = await api<import("./api").Catalog>(state.project, { operation: "git-catalog" });
        const matches = result.remotes.flatMap((r) => r.matches);
        const ids = new Set(matches.map((m) => m.connection + "/" + m.resource));
        const key = matches[0]?.resource;
        if (
          live &&
          ids.size === 1 &&
          matches[0].connection === account.id &&
          !account.resources.find((r) => r.id === key)?.fork &&
          result.remotes.every((r) => !r.blocked)
        ) {
          setResource((current) => current || key);
          setSuggested(key);
        }
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [account.id, account.provider, old, state.project]);
  return (
    <form
      className="ix-box ix-stack"
      onChange={() => setSample(undefined)}
      onSubmit={async (e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        const filters = Object.fromEntries(
          ["label", "type", "project", "state", "assignee", "jql"].map((k) => [k, form.get(k) || ""]),
        );
        let types, labels;
        try {
          types = JSON.parse(String(form.get("types") || "{}"));
          labels = JSON.parse(String(form.get("labels") || "{}"));
        } catch {
          setProblem(t("映射需要有效的 JSON 对象", "Mappings must be JSON objects"));
          return;
        }
        setProblem("");
        const values = {
          connection: account.id,
          account_revision: account.revision,
          id: old?.id,
          revision: old?.revision,
          resource,
          filters,
          types,
          labels,
          history: form.has("history"),
          hook_secret: form.get("secret"),
          remove_hook: form.has("remove_hook"),
        };
        if (!sample) setSample(await state.act<Preview>({ operation: "preview", ...values }));
        else if (await state.act({ operation: "bind", ...values })) close();
      }}
    >
      <div className="ix-row">
        <strong>{t("选择工单来源", "Select issue source")}</strong>
        <button type="button" className="ix-end" onClick={close} aria-label={t("取消", "Cancel")}>
          <X size={14} />
        </button>
      </div>
      <small>
        {identity(account)} → {state.project} · {t("仅当前授权身份可见", "Visible to the connected identity only")}
      </small>
      <label>
        {t("仓库、团队或项目", "Repository, team or project")}
        <select required value={resource} onChange={(e) => setResource(e.target.value)}>
          <option value="">{t("请选择", "Choose a source")}</option>
          {account.resources.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name} {r.id === suggested ? t("· 匹配当前仓库", "· matches checkout") : ""}
            </option>
          ))}
        </select>
      </label>
      <div className="ix-grid">
        {[
          ["label", t("标签", "Label")],
          ["type", t("类型", "Type")],
          ["assignee", t("负责人", "Assignee")],
          ...(account.provider === "linear" ? [["project", t("项目", "Project")]] : []),
          ...(account.provider === "jira" ? [["jql", "JQL"]] : []),
        ].map(([k, v]) => (
          <label key={k}>
            {v}
            <input name={k} defaultValue={old?.filters[k]} />
          </label>
        ))}
        <label>
          {t("状态", "State")}
          <select name="state" defaultValue={old?.filters.state || ""}>
            <option value="">{t("全部已读取", "All observed")}</option>
            <option value="open">Open</option>
            <option value="closed">Closed</option>
          </select>
        </label>
      </div>
      <label className="ix-inline">
        <input name="history" type="checkbox" defaultChecked={old?.history} />
        {t("包含历史已关闭工单", "Include closed issue history")}
      </label>
      <details>
        <summary>{t("类型映射与 Webhook", "Mappings and webhook")}</summary>
        <small>bugfix · feat · group · triage</small>
        {["types", "labels"].map((k) => (
          <label key={k}>
            {k === "types" ? t("类型或 ID", "Type or ID") : t("标签", "Label")}
            <input
              name={k}
              placeholder={'{"story":"feat"}'}
              defaultValue={old ? JSON.stringify(k === "types" ? old.types : old.labels) : ""}
            />
          </label>
        ))}
        <label>
          {t("Webhook 密钥（选填）", "Webhook secret (optional)")}
          <input type="password" name="secret" minLength={24} autoComplete="new-password" />
        </label>
      </details>
      {old?.hook_id && (
        <label className="ix-inline">
          <input name="remove_hook" type="checkbox" />
          {t("删除现有 Webhook", "Remove current webhook")}
        </label>
      )}
      {problem && <p role="alert">{problem}</p>}
      {sample && (
        <div className="ix-stack">
          <b>
            {sample.resource} · {t("部分预览", "Partial preview")}
          </b>
          {sample.sample.map((r) => (
            <div key={r.qualified} className="ix-row">
              <span className="ix-tag">{r.included ? r.kind : t("已排除", "Excluded")}</span>
              {r.qualified} · {r.title}
            </div>
          ))}
          <small>
            {t(
              "保存后立即开始读取，之后每 5 分钟同步。",
              "Saving starts the first read, then refreshes every five minutes.",
            )}
          </small>
        </div>
      )}
      <button className="ix-primary" disabled={!resource || state.busy}>
        {sample ? t("确认绑定并同步", "Confirm and sync") : t("预览工单", "Preview issues")}
      </button>
    </form>
  );
}

export function IntegrationSettings({ project, writable }: { project: string; writable: boolean }) {
  const t = useTr();
  const state = useIntegrations(project, writable);
  const [connect, setConnect] = useState<{ provider: Provider; existing?: Connection }>();
  const [source, setSource] = useState<{ id: string; binding?: Binding }>();
  const [tab, setTab] = useState<"sources" | "repos">("sources");
  const data = state.data;
  const selected = data?.connections.find((a) => a.id === source?.id);
  if (!project || !writable)
    return (
      <p className="settings-description">
        {t("请选择项目并授权操作后管理连接。", "Select a project and authorize operator access to manage connections.")}
      </p>
    );
  return (
    <div className="ix ix-stack">
      <p>
        {t(
          "账号在工作区统一管理。为当前项目分别选择工单来源和代码仓库。",
          "Manage connections in this workspace. Choose issue sources and code repositories separately for this project.",
        )}
      </p>
      <div className="ix-row">
        {(["sources", "repos"] as const).map((k) => (
          <button aria-pressed={tab === k} key={k} onClick={() => setTab(k)}>
            {k === "sources" ? t("账号与工单", "Accounts & issues") : t("Git 仓库", "Repositories")}
          </button>
        ))}
        {state.busy && <LoadingStatus>{t("处理中…", "Working…")}</LoadingStatus>}
        <button className="ix-end" onClick={() => void state.reload()} aria-label={t("刷新", "Refresh")}>
          <RefreshCw size={14} />
        </button>
      </div>
      {state.error && <p role="alert">{state.error}</p>}
      {tab === "repos" ? (
        <Repositories state={state} />
      ) : (
        <>
          <div className="ix-grid">
            {(Object.keys(providers) as Provider[]).map((provider) => (
              <button
                key={provider}
                onClick={() => {
                  setConnect({ provider });
                  setSource(undefined);
                }}
              >
                <Plug size={15} />
                {providers[provider]}
                <span className="ix-end">+</span>
              </button>
            ))}
          </div>
          {connect && (
            <Connect
              key={connect.provider + connect.existing?.id}
              {...connect}
              state={state}
              cancel={() => setConnect(undefined)}
              done={(a) => {
                setConnect(undefined);
                if (!connect.existing) setSource({ id: a.id });
              }}
            />
          )}
          {data?.connections.map((a) => (
            <div className="ix-box ix-stack" key={a.id}>
              <div className="ix-row">
                <Link2 size={16} />
                <strong>{identity(a)}</strong>
                <span className="ix-tag ix-end">{a.status}</span>
              </div>
              <small>
                {a.resources.length} {t("个可访问资源", "resources")} · {a.capabilities.join(" · ")}
              </small>
              {a.renewable && a.expires && (
                <small>
                  {t("自动续期 · 本次授权有效至", "Automatic renewal · grant expires")} {when(a.expires)}
                </small>
              )}
              <div className="ix-row">
                <button
                  disabled={a.status !== "connected"}
                  onClick={() => {
                    setSource({ id: a.id });
                    setConnect(undefined);
                  }}
                >
                  {t("添加来源", "Add source")}
                </button>
                <button
                  onClick={() => {
                    setConnect({ provider: a.provider, existing: a });
                    setSource(undefined);
                  }}
                >
                  {t("重新授权", "Reconnect")}
                </button>
                <button
                  className="ix-end"
                  disabled={state.busy}
                  onClick={() => {
                    if (
                      window.confirm(
                        t("断开连接并移除以下项目的绑定？", "Disconnect this account for these projects?") +
                          " " +
                          a.projects.join(", "),
                      )
                    )
                      void state.act({
                        operation: "disconnect",
                        connection: a.id,
                        revision: a.revision,
                        projects: a.projects,
                      });
                  }}
                >
                  {t("断开", "Disconnect")}
                </button>
              </div>
            </div>
          ))}
          {selected && (
            <Source
              key={selected.id + source?.binding?.id}
              account={selected}
              old={source?.binding}
              state={state}
              close={() => setSource(undefined)}
            />
          )}
          <strong>{t("当前项目的工单来源", "Issue sources for this project")}</strong>
          {!data?.bindings.length && (
            <small>{t("绑定后，工单与功能页会自动读取。", "Issues and Features populate after binding.")}</small>
          )}
          {data?.bindings.map((b) => (
            <div className="ix-stack ix-box" key={b.id}>
              <div className="ix-row">
                <Check size={15} />
                <b>{b.name}</b>
                <span className="ix-tag ix-end">{b.status}</span>
              </div>
              <small>
                {t("上次尝试", "Last attempt")} {when(b.last_attempt)} · {t("完整读取", "Last complete")}{" "}
                {when(b.last_success)} · {t("下次", "Next")} {b.enabled ? when(b.next_sync) : "—"}
              </small>
              {b.hook_id && (
                <code>
                  {location.origin}/api/projects/{encodeURIComponent(project)}/integrations/hooks/{b.hook_id}
                </code>
              )}
              {b.error && <p role="alert">{b.error}</p>}
              <div className="ix-row">
                <button onClick={() => setSource({ id: b.connection, binding: b })}>{t("编辑", "Edit")}</button>
                {(["refresh", b.enabled ? "pause" : "resume", "remove"] as const).map((op) => (
                  <button
                    key={op}
                    disabled={state.busy || (!b.enabled && op === "refresh")}
                    onClick={() => {
                      if (
                        op !== "remove" ||
                        confirm(t("移除当前项目的来源？", "Remove this source from the current project?"))
                      )
                        void state.act({ operation: op, id: b.id, revision: b.revision });
                    }}
                  >
                    {
                      {
                        refresh: t("立即同步", "Sync now"),
                        pause: t("暂停", "Pause"),
                        resume: t("恢复", "Resume"),
                        remove: t("解除绑定", "Unbind"),
                      }[op]
                    }
                  </button>
                ))}
              </div>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
