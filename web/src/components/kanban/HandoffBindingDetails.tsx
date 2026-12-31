import type { HandoffSummaryProjection } from "../../api/types";
import { asRecord, textValue } from "../../app/shared";
import { extractHandoffColumns } from "./handoffColumnsModel";

export function HandoffBindingDetails({ summary, onEvidence, onActivity, defaultOpen = false }: {
  summary?: HandoffSummaryProjection;
  onEvidence?: () => void;
  onActivity?: () => void;
  defaultOpen?: boolean;
}) {
  const pipeline = asRecord(summary?.pipeline);
  const workspace = asRecord(pipeline.workspace);
  const inputs = asRecord(summary?.input_recovery);
  const checkpoint = asRecord(inputs.checkpoint);
  const split = extractHandoffColumns(summary);
  if (!summary?.pipeline && !summary?.input_recovery && !split.hasColumns) return null;
  const value = (row: Record<string, unknown>, key: string) => textValue(row[key]) || "未知";
  const { kernelFacts, agentNotes } = split;

  return <details className="subsection handoff-binding-details" data-testid="handoff-binding-details" open={defaultOpen}>
    <summary>交接单分栏、依据与恢复条件</summary>

    {split.hasColumns && <div className="handoff-columns-grid" data-testid="handoff-columns-split">
      <section className="handoff-col handoff-col-kernel" data-testid="handoff-column-kernel-facts">
        <header className="handoff-col-head">
          <strong>Kernel 核验事实</strong>
          <span className="badge badge-info">权威状态</span>
        </header>
        <dl className="detail-grid compact-detail-grid">
          <dt>运行 / 阶段</dt>
          <dd className="mono">{[kernelFacts.workflowRunId || "—", kernelFacts.stage || kernelFacts.state || "—"].join(" · ")}</dd>
          <dt>当前归属</dt>
          <dd>{kernelFacts.ownerLabel}</dd>
          <dt>冻结代码目标</dt>
          <dd className="mono">{kernelFacts.targetRef || "未冻结"}</dd>
          <dt>已准入结果</dt>
          <dd>{kernelFacts.admittedCount} 项</dd>
          <dt>缺失证据</dt>
          <dd>{kernelFacts.missingEvidence.length ? kernelFacts.missingEvidence.join("、") : "无"}</dd>
          {kernelFacts.unknownEffects.length > 0 && <>
            <dt>结果未明动作</dt>
            <dd className="handoff-warn-text">{kernelFacts.unknownEffects.join("；")}</dd>
          </>}
        </dl>
      </section>

      <section className="handoff-col handoff-col-agent" data-testid="handoff-column-agent-notes">
        <header className="handoff-col-head">
          <strong>Agent 语义备忘</strong>
          <span className="badge badge-muted">非权威</span>
        </header>
        <p className="handoff-non-auth-banner">
          非权威语义备忘：不授予执行权限，不可覆盖 Kernel 核验结论。
        </p>
        <dl className="detail-grid compact-detail-grid">
          {agentNotes.objective && <><dt>任务目标</dt><dd>{agentNotes.objective}</dd></>}
          {agentNotes.nextRequiredAction && <><dt>建议下一步</dt><dd>{agentNotes.nextRequiredAction}</dd></>}
          {agentNotes.blockers.length > 0 && <><dt>自述阻塞</dt><dd>{agentNotes.blockers.join("；")}</dd></>}
          {agentNotes.doNotRepeat.length > 0 && <><dt>避坑/勿重复</dt><dd>{agentNotes.doNotRepeat.join("；")}</dd></>}
          {agentNotes.notes.length > 0 && <><dt>前任备注</dt><dd>{agentNotes.notes.join("；")}</dd></>}
          {!agentNotes.objective && !agentNotes.nextRequiredAction && !agentNotes.blockers.length && !agentNotes.doNotRepeat.length && !agentNotes.notes.length && (
            <><dt>备忘内容</dt><dd className="muted">暂无 Agent 语义备忘</dd></>
          )}
        </dl>
      </section>
    </div>}

    {summary?.pipeline ? <>
      {pipeline.status !== "current" ? <p role="status">当前执行依据不可用：{value(pipeline, "reason")}</p> : null}
      <dl className="detail-grid compact-detail-grid">
        <dt>当前流程</dt><dd>Task Pipeline · {value(pipeline, "pipeline_stage")}</dd>
        <dt>运行 / 执行</dt><dd className="mono">{value(pipeline, "workflow_run_id")} / {value(pipeline, "attempt_id")}</dd>
        <dt>代码目标</dt><dd className="mono">{value(pipeline, "target_ref")}</dd>
        <dt>任务现场</dt><dd>{workspace.status === "bound" ? <span className="mono">{value(workspace, "path")}</span>
          : <>不可用：{value(workspace, "reason")}</>}</dd>
      </dl>
    </> : null}

    {summary?.input_recovery ? <dl className="detail-grid compact-detail-grid">
      <dt>必要输入</dt><dd>{inputs.status === "bound" ? `${inputs.required_visible ?? "未知"} 项；历史读取缺口 ${inputs.historical_missing ?? "未知"} 项`
        : inputs.status === "rebind_required" ? "绑定已过期，等待受控重新绑定" : "当前输入依据不可用"}</dd>
      <dt>当前会话保留</dt><dd>未知；历史读取不能证明当前仍保留内容</dd>
      <dt>现场保存</dt><dd>{checkpoint.status === "bound" || checkpoint.status === "captured" ? "已有绑定快照" : "未取得当前有效快照"}
        {textValue(checkpoint.reason) ? <p>{textValue(checkpoint.reason)}</p> : null}</dd>
    </dl> : null}

    <p className="muted">快照不包含忽略文件、Git 历史和运行时状态；旧执行是否已停止仍需单独确认。</p>
    <p className="muted">保存与读取记录不授予执行权限。恢复仍需核对身份、任务现场和执行权。</p>
    {(onEvidence || onActivity) && <div className="button-row">
      {onEvidence && <button type="button" className="icon-button" onClick={onEvidence}>查看输入与成果</button>}
      {onActivity && <button type="button" className="icon-button" onClick={onActivity}>查看交接历史</button>}
    </div>}
  </details>;
}
