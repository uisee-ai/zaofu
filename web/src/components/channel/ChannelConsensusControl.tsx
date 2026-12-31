import { useEffect, useState } from "react";
import { getChannelPrdDocument, type ChannelPrdDocument, type ChannelPrdSelection } from "../../api/channelDelivery";

const bareDigest = (value: unknown) => String(value || "").replace(/^sha256:/, "");
const describe = (value: unknown) => typeof value === "string" ? value : JSON.stringify(value);

/** Remounted for each project/thread/PRD/readiness identity by ChannelPage. */
export function ChannelConsensusControl({ selection, artifactRef, consensus, actionReady, busy, onDecision }: {
  selection: ChannelPrdSelection; artifactRef: string; consensus: Record<string, unknown>;
  actionReady: boolean; busy: boolean;
  onDecision: (decision: "confirm" | "block", blocker: string, acceptRisk: boolean) => Promise<void>;
}) {
  const [blocker, setBlocker] = useState("");
  const [accepted, setAccepted] = useState(false);
  const [readiness, setReadiness] = useState<ChannelPrdDocument["readiness"]>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const needsRisk = ["needs_owner", "needs_multi_lens"].includes(String(consensus.readiness_verdict));
  const planningOnly = consensus.readiness_verdict === "ready" && consensus.implementation_start === false;
  const blockers = Array.isArray(consensus.blocked) ? consensus.blocked : [];
  const reviewBlocked = blockers.length > 0 || !!consensus.revision_pending || consensus.status === "blocked";
  const [editing, setEditing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [sent, setSent] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const disabled = !actionReady || busy || submitting;
  const signed = Object.keys(consensus.signed ?? {});
  const waiting = Array.isArray(consensus.required_signers)
    && consensus.required_signers.some(id => !signed.includes(id));
  const unassessed = consensus.readiness_verdict === "unassessed";
  async function submit(decision: "confirm" | "block") {
    if (disabled || sent) return;
    setSubmitting(true);
    setErrorMessage("");
    try {
      await onDecision(decision, decision === "block" ? blocker.trim() : "",
        decision === "confirm" && (needsRisk || planningOnly) && accepted);
      setSent(decision);
    } catch (reason) {
      setErrorMessage(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setSubmitting(false);
    }
  }
  useEffect(() => {
    if (!needsRisk && !planningOnly) return;
    const controller = new AbortController();
    setReadiness(undefined); setAccepted(false); setError("");
    getChannelPrdDocument(selection, controller.signal).then(doc => {
      if (controller.signal.aborted) return;
      if (doc.artifact_ref !== artifactRef || bareDigest(doc.artifact_digest) !== bareDigest(selection.digest)
        || doc.revision !== selection.revision || doc.channel_id !== selection.channelId || doc.thread_id !== selection.threadId
        || !doc.readiness || doc.readiness.ref !== consensus.readiness_ref
        || bareDigest(doc.readiness.digest) !== bareDigest(consensus.readiness_digest)
        || doc.readiness.verdict !== consensus.readiness_verdict
        || (planningOnly && doc.readiness.implementation_start !== false)
        || !Array.isArray(doc.readiness.gaps) || !Array.isArray(doc.readiness.risks)) {
        throw new Error("PRD 风险版本不一致，请重新打开当前版本。");
      }
      setReadiness(doc.readiness);
    }).catch(reason => { if (!controller.signal.aborted) setError(String(reason)); });
    return () => controller.abort();
  }, [attempt]); // Identity changes remount this component.
  return <div className="channel-consensus-control" data-testid="channel-consensus-control">

    {(needsRisk || planningOnly) && !consensus.human_confirmed ? <section className="channel-readiness-risks" data-testid="channel-readiness-risks">
      <strong>{planningOnly ? "当前版本仅允许规划" : "当前 PRD 仍有未解决项或风险"}</strong>
      {planningOnly ? <p>可以只确认文档。如需继续执行，请明确接受本版本风险，再分别批准 Task 和 Workflow。</p> : null}
      {error ? <><p role="alert">{error}</p><button className="icon-button" type="button" onClick={() => setAttempt(attempt + 1)}>Retry</button></>
        : !readiness ? <p role="status">正在读取当前版本的完整风险说明…</p> : <>
          <p>{readiness.reason}</p>
          {readiness.gaps.length ? <><p>未解决项</p><ul>{readiness.gaps.map((item, index) => <li key={index}>{describe(item)}</li>)}</ul></> : null}
          {readiness.risks.length ? <><p>风险</p><ul>{readiness.risks.map((item, index) => <li key={index}>{describe(item)}</li>)}</ul></> : null}
          {!reviewBlocked ? <label><input type="checkbox" checked={accepted} disabled={disabled || !!sent}
            onChange={event => setAccepted(event.target.checked)} />{planningOnly ? "我允许在分别批准 Task 和 Workflow 后执行，并接受本版本列明的风险。" : "我接受本版本上列未解决项和风险，并允许在分别批准 Task 和 Workflow 后执行。"}</label> : null}
        </>}
    </section> : null}
    {errorMessage && <p role="alert">{errorMessage}</p>}
    {reviewBlocked ? <div className="prd-blocked" role="status">
      <strong>已要求修改 · 等待新版本</strong>
      {blockers.map((row, index) => <p key={index}>{String(row.blocker_question || row.summary || row.reason || row.dissent || "")}</p>)}
    </div> : consensus.human_confirmed ? <span className="prd-confirmed" role="status">
      ✓ 已批准此版本 · {waiting ? "等待其余成员签署" : "等待流程确认评审结果"}
    </span>
      : sent ? <span role="status">{sent === "block" ? "已提交修改意见" : "已提交确认"} · 正在同步评审状态</span>
      : editing ? <form className="prd-feedback" onSubmit={event => {
        event.preventDefault();
        if (blocker.trim()) void submit("block");
      }}>
        <label>修改意见
          <textarea autoFocus onFocus={event => event.currentTarget.form?.scrollIntoView({ block: "nearest" })} rows={3} placeholder="说明需要修改的内容或验收条件…" value={blocker}
            disabled={disabled} onChange={event => setBlocker(event.target.value)} />
        </label>
        <div className="prd-decision-bar">
          <button className="icon-button" type="button" disabled={submitting} onClick={() => { setEditing(false); setErrorMessage(""); }}>取消</button>
          <button className="icon-button primary" type="submit" disabled={disabled || !blocker.trim()}>提交修改意见</button>
        </div>
      </form> : <div className="prd-decision-bar">
        <span>{!actionReady ? "当前为只读会话" : unassessed ? "尚未评估就绪度，暂不能批准"
          : accepted ? "接受风险后仍须分别批准 Task 和 Workflow，本次不会创建任务或开始执行"
          : needsRisk ? "确认此版本需明确接受风险。如不接受，请要求修改"
          : `仅确认 v${selection.revision} 的需求范围，不会创建任务或开始执行`}</span>
        <button className="icon-button" type="button" disabled={disabled} onClick={() => { setEditing(true); setErrorMessage(""); }}>要求修改</button>
        <button className="icon-button primary" type="button" data-testid="channel-approve-prd"
          disabled={disabled || unassessed || (needsRisk && (!readiness || !accepted || Boolean(error))) || (planningOnly && accepted && (!readiness || Boolean(error)))}
          onClick={() => void submit("confirm")}>{needsRisk || (planningOnly && accepted) ? "接受风险并确认" : `批准 PRD v${selection.revision}`}</button>
      </div>}
  </div>;
}
