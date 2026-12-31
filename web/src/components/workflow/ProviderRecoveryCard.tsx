import { useState } from "react";
import { postAction } from "../../api/client";
import type { WorkflowWait } from "../../api/types";

type Props = { wait: WorkflowWait; projectId: string; zh: boolean };
type Member = NonNullable<WorkflowWait["provider"]>["members"][number];

function Worker({ wait, projectId, zh, member }: Props & { member: Member }) {
  const t = (cn: string, en: string) => zh ? cn : en;
  const [busy, setBusy] = useState(false);
  const [requested, setRequested] = useState(false);
  const [error, setError] = useState("");
  const act = async (verify: boolean) => {
    setBusy(true);
    setError("");
    // Reserve a tab in the gesture. Never put the URL in React state, markup or a toast.
    const tab = verify ? window.open("about:blank", "_blank") : null;
    if (tab) tab.opener = null;
    try {
      if (verify && !tab) {
        setError(t("请允许弹出验证窗口后重试。", "Allow pop-ups to open verification."));
        return;
      }
      const result = await postAction(verify ? "provider-verification-link" : "provider-recheck",
        { run_id: wait.run_id, event_id: member.event_id }, projectId);
      if (!result.ok) throw new Error();
      if (tab) {
        const url = result.verification_url ?? "";
        if (url.length > 4096 || !/^https:\/\/accounts\.google\.com\/(?:v3\/)?signin\/continue\?[^\s\p{Cc}\\#]+$/u.test(url)) {
          throw new Error();
        }
        tab.location.replace(url);
      } else {
        setRequested(true);
      }
    } catch {
      tab?.close();
      setError(t("无法处理，请刷新并检查操作权限。", "Refresh and check operator access."));
    } finally {
      setBusy(false);
    }
  };
  const checking = member.state === "checking";
  const manual = member.state === "manual";
  const beforeReset = wait.provider?.kind === "quota" && Date.parse(wait.provider.reset_at) > Date.now();
  const pending = member.state === "requested" || (member.state === "waiting" && requested);
  return <div className="wf-provider-worker">
    <strong>{member.instance_id}</strong> <span>{member.task_id}</span>
    <div className="wf-provider-actions">
      {member.can_verify && !checking && <button type="button" disabled={busy} onClick={() => void act(true)}>
        {t("前往 Google 验证", "Verify with Google")} ↗
      </button>}
      {member.can_recheck && !pending && !beforeReset && <button type="button" disabled={busy} onClick={() => void act(false)}>
        {wait.provider?.kind === "verification" ? t("已验证，重新检查", "Verified, recheck") : t("重新检查", "Recheck")}
      </button>}
    </div>
    <small role="status">{error || (manual ? t("未确认送达，请检查执行器终端。", "Delivery unconfirmed. Inspect the terminal.")
      : checking ? t("等待同一会话的新回复。", "Waiting for a new reply in this session.")
      : pending ? t("已申请复查，等待执行器可用。", "Recheck requested. Waiting for the worker to be ready.") : "")}</small>
  </div>;
}

export function providerLabel(p: NonNullable<WorkflowWait["provider"]>, zh: boolean) {
  const t = (cn: string, en: string) => zh ? cn : en;
  const labels = {
    verification: t("需要验证账号", "Account verification required"),
    authentication: t("请在执行器终端重新登录", "Sign in again in the worker terminal"),
    permission: t("请检查执行器权限", "Review permissions in the worker terminal"),
    quota: t("可用额度已耗尽", "Quota exhausted"),
    network: t("连接中断", "Connection interrupted"),
    session: t("会话已损坏，请重新建立会话", "Session damaged. Start a fresh session."),
    unknown: t("请检查执行器错误", "Inspect the worker error"),
  };
  return labels[p.kind];
}

export function ProviderRecoveryCard(props: Props) {
  const { wait, zh } = props;
  const p = wait.provider;
  if (!p) return null;
  const t = (cn: string, en: string) => zh ? cn : en;
  return <div className="wf-provider">
    <strong>{p.backend} · {providerLabel(p, zh)}</strong>
    {p.kind === "verification" && <p>{t("请在 Google 完成验证。没有链接时请查看执行器终端。请勿在聊天中发送验证码。",
      "Verify with Google. If no link is available, check the terminal. Keep verification codes out of chat.")}</p>}
    {p.reset_at && <small>{t("额度重置时间", "Quota resets")} <time dateTime={p.reset_at}>
      {new Date(p.reset_at).toLocaleString(zh ? "zh-CN" : "en-US")}</time>
      {p.auto_retry && p.members.some(m => m.state === "waiting") && t(" · 到时自动重试一次", " · One automatic retry at reset")}</small>}
    {p.members.map(member => <Worker key={member.event_id} member={member} {...props} />)}
  </div>;
}
