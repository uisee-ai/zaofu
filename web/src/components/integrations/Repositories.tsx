import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowDown, ArrowUp, ExternalLink, GitBranch, X } from "lucide-react";
import {
  api,
  identity,
  settingsUrl,
  useIntegrations,
  useTr,
  when,
  type Catalog,
  type Direction,
  type IntegrationState,
} from "./api";

function useCatalog(project: string) {
  const [catalog, set] = useState<Catalog>();
  const [error, fail] = useState("");
  useEffect(() => {
    let live = true;
    api<Catalog>(project, { operation: "git-catalog" })
      .then((c) => {
        if (live) set(c);
      })
      .catch((e) => {
        if (live) fail(String(e));
      });
    return () => {
      live = false;
    };
  }, [project]);
  return { catalog, error };
}
function KeyPicker({ keys }: { keys: string[] }) {
  const t = useTr();
  return (
    <label>
      SSH Agent
      <select name="fingerprint" required>
        <option value="">
          {keys.length
            ? t("选择密钥指纹", "Select a key fingerprint")
            : t("未找到 SSH Agent 密钥", "No SSH agent key available")}
        </option>
        {keys.map((k) => (
          <option key={k}>{k}</option>
        ))}
      </select>
    </label>
  );
}

function BindingForm({
  direction,
  state,
  catalog,
}: {
  direction: Direction;
  state: IntegrationState;
  catalog: Catalog;
}) {
  const t = useTr();
  const saved = state.data?.repositories[direction];
  const options = catalog.remotes
    .filter((r) => r.direction === direction)
    .flatMap((remote) =>
      remote.matches.map((match) => ({
        remote,
        match,
        value: JSON.stringify([remote.alias, match.connection, match.resource]),
        account: state.data?.connections.find((a) => a.id === match.connection),
      })),
    );
  const [choice, select] = useState(
    saved
      ? JSON.stringify([saved.alias, saved.connection, saved.resource])
      : options.length === 1 && !options[0].account?.resources.find((r) => r.id === options[0].match.resource)?.fork
        ? options[0].value
        : "",
  );
  const current = options.find((o) => o.value === choice);
  const isPush = direction === "push";
  const account = current?.account;
  const can = account?.capabilities.includes(isPush ? "git_write" : "git_read");
  return (
    <form
      className="ix-stack ix-box"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!current || !account) return;
        const form = new FormData(e.currentTarget);
        await state.act({
          operation: "git-bind",
          direction,
          revision: saved?.revision,
          connection: account.id,
          account_revision: account.revision,
          resource: current.match.resource,
          alias: current.remote.alias,
          branch: form.get("branch"),
          fingerprint: form.get("fingerprint") || "",
        });
      }}
    >
      <div className="ix-row">
        {isPush ? <ArrowUp size={16} /> : <ArrowDown size={16} />}
        <strong>{isPush ? t("Push 目标", "Push destination") : t("Pull 来源", "Pull source")}</strong>
        {saved && (
          <span className="ix-tag ix-end">
            {saved.name} · {saved.alias}
          </span>
        )}
      </div>
      <select aria-label={direction} value={choice} onChange={(e) => select(e.target.value)}>
        <option value="">{t("选择账号和远端", "Select account and remote")}</option>
        {options.map(({ value, account, remote }) => (
          <option key={value} value={value}>
            {account && identity(account)} · {remote.alias} / {remote.path} · {remote.transport}
          </option>
        ))}
      </select>
      <label>
        {t("默认远端分支", "Default remote branch")}
        <input
          name="branch"
          defaultValue={saved?.branch}
          placeholder={t("留空使用当前分支", "Use current branch if empty")}
        />
      </label>
      {current?.remote.transport === "ssh" && <KeyPicker keys={catalog.keys} />}
      {!options.length && (
        <small>
          {t(
            "没有匹配的已授权远端。请连接仓库账号并核对远端地址。",
            "No authorized remote matches. Check the connection and remote address.",
          )}
        </small>
      )}
      {current && !can && (
        <p role="alert">
          {t("请先为该连接启用对应的 Git 权限。", "Enable the corresponding Git permission for this connection.")}
        </p>
      )}
      {isPush && catalog.policy === "local_only" && (
        <small>{t("当前策略禁止对外推送。", "External publication is blocked by policy.")}</small>
      )}
      <div className="ix-row">
        <button className="ix-primary" disabled={state.busy || !can}>
          {t("确认保存", "Save binding")}
        </button>
        {saved && (
          <button
            type="button"
            onClick={() => void state.act({ operation: "git-remove", direction, revision: saved.revision })}
          >
            {t("解除绑定", "Unbind")}
          </button>
        )}
      </div>
    </form>
  );
}

export function Repositories({ state }: { state: IntegrationState }) {
  const { catalog, error } = useCatalog(state.project);
  const t = useTr();
  if (error) return <p role="alert">{error}</p>;
  if (!catalog || !state.data) return <progress />;
  return (
    <div className="ix-stack">
      <small>
        {t(
          "打开项目会恢复绑定。Pull 与 Push 需在工作树栏单独确认。",
          "Bindings are restored on open. Confirm each Pull and Push in the worktree bar.",
        )}
      </small>
      {catalog.remotes
        .filter((r) => !r.matches.length)
        .map((r) => (
          <small key={r.alias + r.direction}>
            {r.alias} · {r.direction} · {r.path || "—"} · {t("未匹配或地址不唯一", "No match or ambiguous endpoint")}
          </small>
        ))}
      {(["pull", "push"] as const).map((d) => (
        <BindingForm key={d + state.data?.repositories[d]?.revision} direction={d} state={state} catalog={catalog} />
      ))}
      {state.data.audit
        .filter((event) => event.action.startsWith("git-"))
        .reverse()
        .map((event, i) => (
          <small key={i}>
            {when(event.time)} · {event.action} · {event.target} {event.after?.slice(0, 9)} {event.outcome}
          </small>
        ))}
    </div>
  );
}

type Preview = {
  operation_id: string;
  checkout: string;
  direction: string;
  target: string;
  identity: string;
  name: string;
  transport: string;
  branch: string;
  head: string;
  remote: string;
  new_branch: boolean;
  ahead: number;
  behind: number;
  location: string;
  commits: string[];
  destination: string;
};
type Receipt = { operation_id: string; outcome: string; reason?: string; after?: string; destination?: string };
function Approval({
  state,
  plan,
  done,
  cancel,
}: {
  state: IntegrationState;
  plan: Preview;
  done: (receipt: Receipt) => void;
  cancel: () => void;
}) {
  const t = useTr();
  const [create, set] = useState(false);
  return (
    <div className="ix-box ix-stack">
      <strong>
        {plan.direction.toUpperCase()} · {plan.name} / {plan.target}
      </strong>
      <small>
        {plan.identity} · {plan.transport} · {plan.destination || plan.location}
      </small>
      {plan.head && (
        <code>
          {plan.branch} · {plan.head.slice(0, 10)} ⇄ {plan.target} ·{" "}
          {plan.remote.slice(0, 10) || t("新分支", "New branch")}
        </code>
      )}
      <small>
        ↑ {plan.ahead} {t("领先", "ahead")} · ↓ {plan.behind} {t("落后", "behind")}
      </small>
      {plan.commits.length > 0 && <pre>{plan.commits.join("\n")}</pre>}
      {plan.new_branch && (
        <label className="ix-inline">
          <input type="checkbox" checked={create} onChange={(e) => set(e.target.checked)} />
          {t("确认创建远端分支", "Create this remote branch")}
        </label>
      )}
      <div className="ix-row">
        <button
          type="button"
          className="ix-primary"
          disabled={state.busy || (plan.new_branch && !create)}
          onClick={async () => {
            const receipt = await state.act<Receipt>({
              operation: "git-confirm",
              operation_id: plan.operation_id,
              checkout: plan.checkout,
              confirmed: true,
              create_branch: create,
            });
            if (receipt) done(receipt);
          }}
        >
          {t("确认执行", "Confirm")} {plan.direction}
        </button>
        <button type="button" onClick={cancel}>
          {t("取消", "Cancel")}
        </button>
      </div>
    </div>
  );
}

export function ClonePanel({ project, opened }: { project: string; opened: (path: string) => void }) {
  const t = useTr();
  const state = useIntegrations(project);
  const { catalog } = useCatalog(project);
  const [selected, set] = useState("");
  const [scheme, select] = useState("https");
  const [plan, show] = useState<Preview>();
  const [error, fail] = useState("");
  const choices =
    state.data?.connections
      .filter((a) => a.capabilities.includes("git_read") && a.status === "connected")
      .flatMap((account) =>
        account.resources.map((resource) => ({ account, resource, key: account.id + "/" + resource.id })),
      ) || [];
  const current = choices.find((c) => c.key === selected);
  return (
    <details className="ix">
      <summary>{t("从 GitHub / GitLab 打开", "Open from GitHub / GitLab")}</summary>
      <div className="ix-stack">
        {!choices.length && (
          <a href={settingsUrl(project)}>{t("连接有 Git 读取权限的账号", "Connect an account with Git read access")}</a>
        )}
        {choices.length > 0 && (
          <form
            className="ix-stack"
            onChange={() => show(undefined)}
            onSubmit={async (e) => {
              e.preventDefault();
              if (!current) return;
              const form = new FormData(e.currentTarget);
              fail("");
              if ((e.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "existing") {
                const existing = await state.act<{ destination: string }>({
                  operation: "git-existing",
                  connection: current.account.id,
                  account_revision: current.account.revision,
                  resource: current.resource.id,
                  directory: form.get("directory"),
                });
                if (existing) opened(existing.destination);
                return;
              }
              show(
                await state.act<Preview>({
                  operation: "git-preview",
                  direction: "clone",
                  connection: current.account.id,
                  account_revision: current.account.revision,
                  resource: current.resource.id,
                  transport: scheme,
                  branch: form.get("branch"),
                  directory: form.get("directory"),
                  fingerprint: form.get("fingerprint") || "",
                }),
              );
            }}
          >
            <select
              required
              aria-label={t("代码仓库", "Repository")}
              value={selected}
              onChange={(e) => set(e.target.value)}
            >
              <option value="">{t("选择仓库", "Choose repository")}</option>
              {choices.map((c) => (
                <option key={c.key} value={c.key}>
                  {identity(c.account)} · {c.resource.name}
                </option>
              ))}
            </select>
            {current && (
              <div key={selected} className="ix-stack">
                <label>
                  {t("分支", "Branch")}
                  <input name="branch" required defaultValue={current.resource.branch} />
                </label>
                <label>
                  {t("目录名（与当前项目同级）", "Directory beside the current project")}
                  <input name="directory" required defaultValue={current.resource.name.split("/").pop()} />
                </label>
                <select value={scheme} aria-label={t("传输协议", "Transport")} onChange={(e) => select(e.target.value)}>
                  <option value="https">HTTPS</option>
                  <option value="ssh">SSH</option>
                </select>
                {scheme === "ssh" && <KeyPicker keys={catalog?.keys || []} />}
                <div className="ix-row">
                  <button disabled={state.busy} value="existing">
                    {t("核对并打开已有目录", "Check existing checkout")}
                  </button>
                  <button disabled={state.busy}>{t("预览克隆", "Preview clone")}</button>
                </div>
              </div>
            )}
          </form>
        )}
        {plan && (
          <Approval
            state={state}
            plan={plan}
            cancel={() => show(undefined)}
            done={(r) => {
              if (r.outcome === "completed" && r.destination) opened(r.destination);
              else fail(r.reason || r.outcome);
              show(undefined);
            }}
          />
        )}
        {(state.error || error) && <p role="alert">{state.error || error}</p>}
      </div>
    </details>
  );
}

function GitDialog({
  project,
  checkout,
  close,
  updated,
}: {
  project: string;
  checkout: string;
  close: () => void;
  updated: () => void;
}) {
  const state = useIntegrations(project);
  const ref = useRef<HTMLDialogElement>(null);
  const t = useTr();
  const [plan, setPlan] = useState<Preview>();
  const [receipt, setReceipt] = useState<Receipt>();
  const [status, setStatus] = useState<Preview>();
  const { catalog } = useCatalog(project);
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  return createPortal(
    <dialog ref={ref} className="ix ix-dialog" onCancel={close}>
      <div className="ix-stack">
        <div className="ix-row">
          <strong>{t("Git 仓库", "Git repositories")}</strong>
          <a href={settingsUrl(project)}>{t("管理连接", "Manage connections")}</a>
          <button type="button" className="ix-end" onClick={close} aria-label={t("关闭", "Close")}>
            <X size={16} />
          </button>
        </div>
        {state.error && <p role="alert">{state.error}</p>}
        {state.busy && <progress />}
        {receipt && (
          <p role="status">
            {receipt.outcome} · {receipt.reason || receipt.after?.slice(0, 10)}
          </p>
        )}
        {receipt?.outcome === "review" && (
          <button
            disabled={state.busy}
            onClick={async () => {
              const result = await state.act<Receipt>({
                operation: "git-confirm",
                operation_id: receipt.operation_id,
                confirmed: true,
                checkout,
              });
              if (result) setReceipt(result);
            }}
          >
            {t("核对实际分支状态", "Reconcile branch state")}
          </button>
        )}
        {receipt?.outcome === "blocked" && (
          <small>
            {t(
              "如主分支受保护，请核对权限并选择新的主题分支，再通过 PR 或 MR 审核。",
              "For a protected branch, check access and preview a topic branch for PR or MR review.",
            )}
          </small>
        )}
        {state.data &&
          !plan &&
          (["pull", "push"] as const).map((direction) => {
            const saved = state.data?.repositories[direction];
            const account = state.data?.connections.find((a) => a.id === saved?.connection);
            const url = account?.resources.find((r) => r.id === saved?.resource)?.url;
            const matched = catalog?.remotes.some(
              (r) =>
                r.alias === saved?.alias &&
                r.direction === direction &&
                r.matches.some((m) => m.connection === saved?.connection && m.resource === saved?.resource),
            );
            const permitted =
              account?.status === "connected" &&
              account.capabilities.includes(direction === "push" ? "git_write" : "git_read") &&
              matched &&
              !(direction === "push" && catalog?.policy === "local_only");
            return (
              <form
                className="ix-box ix-stack"
                key={direction}
                onSubmit={async (e) => {
                  e.preventDefault();
                  setReceipt(undefined);
                  const branch = new FormData(e.currentTarget).get("branch");
                  setStatus(undefined);
                  if ((e.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "status") {
                    setStatus(await state.act<Preview>({ operation: "git-status", direction, branch, checkout }));
                  } else {
                    setPlan(await state.act<Preview>({ operation: "git-preview", direction, branch, checkout }));
                  }
                }}
              >
                <strong>
                  {direction === "pull" ? t("Pull 来源", "Pull source") : t("Push 目标", "Push destination")}
                </strong>
                {saved && account ? (
                  <>
                    <div className="ix-row">
                      {identity(account)} · {saved.alias}
                      {url && (
                        <a href={url} target="_blank" rel="noreferrer">
                          {saved.name} <ExternalLink size={12} />
                        </a>
                      )}
                    </div>
                    <label>
                      {t("远端分支", "Remote branch")}
                      <input name="branch" defaultValue={saved.branch} placeholder={t("当前分支", "Current branch")} />
                    </label>
                    <small>
                      {saved.transport} · {catalog?.policy} · {account.status}
                    </small>
                    {catalog && !permitted && (
                      <small>
                        {t(
                          "核对远端地址、权限与项目策略后再试。",
                          "Check the remote, grant and project policy in Settings.",
                        )}
                      </small>
                    )}
                    {status?.direction === direction && (
                      <code>
                        {status.branch} → {status.target} · ↑ {status.ahead} ↓ {status.behind}
                      </code>
                    )}
                    <div className="ix-row">
                      <button disabled={state.busy || !permitted} value="status">
                        {t("刷新状态", "Refresh status")}
                      </button>
                      <button disabled={state.busy || !permitted}>
                        {t("预览", "Preview")} {direction === "pull" ? "Pull" : "Push"}
                      </button>
                    </div>
                  </>
                ) : (
                  <small>{t("尚未绑定，请在设置中选择仓库。", "Choose a repository in Settings.")}</small>
                )}
              </form>
            );
          })}
        {plan && (
          <Approval
            state={state}
            plan={plan}
            cancel={() => setPlan(undefined)}
            done={(r) => {
              setPlan(undefined);
              setReceipt(r);
              updated();
            }}
          />
        )}
      </div>
    </dialog>,
    document.body,
  );
}
export function GitControl({
  project,
  checkout,
  disabled,
  updated,
}: {
  project: string;
  checkout: string;
  disabled: boolean;
  updated: () => void;
}) {
  const [open, set] = useState(false);
  return (
    <>
      <button type="button" disabled={disabled} onClick={() => set(true)}>
        <GitBranch size={14} /> Pull / Push
      </button>
      {open && <GitDialog project={project} checkout={checkout} close={() => set(false)} updated={updated} />}
    </>
  );
}
