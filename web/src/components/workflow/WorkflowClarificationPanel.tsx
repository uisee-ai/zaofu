import { ArrowRight, Check, ChevronDown, FileDiff, FileText, Folder, MessageCircleQuestion, Pencil, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";

import type { WorkflowRequestDetail } from "../../api/types";
import { usePlanText } from "./WorkflowExecutionPlan";
import { asRecord, asRecordArray, asStringArray, textValue } from "../../app/shared";
import {
  AskUserQuestion,
  type AskUserQuestionAnswer,
} from "../common/AskUserQuestion";
import { StatusBadge } from "./WorkflowProposalParts";

const deliveryQuestion = "How should this follow-up Issue be delivered? Choose report_only or ship_candidate.";

export function WorkflowClarificationPanel({
  actionReady,
  actionState,
  busyAction,
  detail,
  focused = false,
  onClarify,
  onPrepare,
}: {
  actionReady: boolean;
  actionState: string;
  busyAction: string;
  detail: WorkflowRequestDetail;
  focused?: boolean;
  onClarify: (payload: Record<string, unknown>) => void;
  onPrepare: (payload: Record<string, unknown>) => void;
}) {
  const t = usePlanText();
  const { result: request, requirement, links } = detail;
  const requestId = textValue(request.request_id);
  const requestStatus = textValue(request.status);
  const selectedKind: Record<string, string> = { IssueFlow: "issue", PrdFlow: "prd", RefactorFlow: "refactor", Workflow: "workflow" };
  const requestKind = selectedKind[textValue(request.selected_flow_family)] || textValue(request.kind);
  const requirementDigest = textValue(request.requirement_spec_digest);
  const intakeRef = textValue(links.intake_ref);
  const [objective, setObjective] = useState(textValue(requirement.objective));
  const [sourceRoot, setSourceRoot] = useState(textValue(requirement.source_root));
  const [targetRoot, setTargetRoot] = useState(textValue(requirement.target_root));
  const [acceptance, setAcceptance] = useState(asStringArray(requirement.acceptance).join("\n"));
  const [constraints, setConstraints] = useState(asStringArray(requirement.constraints).join("\n"));
  const [editing, setEditing] = useState(false);
  const [customAnswer, setCustomAnswer] = useState(false);
  const [customTarget, setCustomTarget] = useState<string | null>(null);
  useEffect(() => {
    setObjective(textValue(requirement.objective));
    setSourceRoot(textValue(requirement.source_root));
    setTargetRoot(textValue(requirement.target_root));
    setAcceptance(asStringArray(requirement.acceptance).join("\n"));
    setConstraints(asStringArray(requirement.constraints).join("\n"));
    setEditing(false);
    setCustomAnswer(false);
    setCustomTarget(null);
  }, [requestId, requirement.revision]);
  const openQuestions = asStringArray(request.open_questions ?? requirement.open_questions);
  const deliveryChoice = !!asRecord(requirement.task_input_binding).issue_delivery_parent && openQuestions.includes(deliveryQuestion);
  const offer = focused && openQuestions.length === 1 ? detail.input_confirmation : null;
  const showOffer = offer && !customAnswer;
  const questionBatch = openQuestions.slice(0, 3);
  const remainingOpenQuestions = openQuestions.slice(3);
  const clarificationAnswerCount = asRecordArray(
    requirement.clarification_answers,
  ).length;
  const requirementRevision = Number(requirement.revision || 0);
  const preparePayload = {
    request_id: requestId,
    intake_ref: intakeRef,
    kind: requestKind,
    allow_missing_env: true,
    expected_revision: requirementRevision,
    expected_requirement_digest: requirementDigest,
    retry_failed: ["preparation_failed", "preparation_blocked"].includes(requestStatus),
  };

  if (["ready", "preparation_failed", "preparation_blocked"].includes(requestStatus) && !editing) {
    return (
      <section className="workflow-clarification compact" data-testid="workflow-ready-to-prepare">
        <div className="workflow-clarification-head">
          <div>
            <span className="eyebrow">Requirement revision</span>
            <strong>Requirement confirmed</strong>
          </div>
          <button type="button" disabled={!actionReady || busyAction !== ""}
            onClick={() => setEditing(true)}>修改需求与配置约束</button>
          <button
            className="icon-button primary"
            disabled={!actionReady || busyAction !== "" || !intakeRef}
            title={!actionReady ? actionState : "Build the exact proposal for this revision"}
            type="button"
            onClick={() => onPrepare(preparePayload)}
          >
            <FileDiff aria-hidden="true" size={16} />
            {busyAction === "workflow-prepare" ? "Preparing" : requestStatus === "ready" ? "Prepare proposal" : "Recheck & retry preparation"}
          </button>
        </div>
      </section>
    );
  }
  if (!["clarifying", "draft", "ready", "rejected", "preparation_failed", "preparation_blocked"].includes(requestStatus)) return null;

  // An absent root can be supplied by an explicit answer to a canonical field prompt.
  const clarificationPayload = {
    ...preparePayload,
    objective,
    source_root: sourceRoot || (requirement.source_root ? "" : undefined),
    target_root: targetRoot || (requirement.target_root ? "" : undefined),
    // An unedited criterion may itself span multiple lines. Keep its original boundaries.
    acceptance: (requestStatus === "rejected" || deliveryChoice) && acceptance === asStringArray(requirement.acceptance).join("\n")
      ? undefined : multilineValues(acceptance),
    constraints: (requestStatus === "rejected" || deliveryChoice) && constraints === asStringArray(requirement.constraints).join("\n")
      ? undefined : multilineValues(constraints),
    requested_by: "web",
  };
  const fields = (
    <div className="wf-requirement-fields">
      <label>
        <span>{t("需求目标", "Objective")}</span>
        <textarea
          aria-label={t("需求目标", "Objective")}
          rows={focused ? 5 : 3}
          value={objective}
          onChange={(event) => setObjective(event.target.value)}
        />
      </label>
      <div className="workflow-clarification-paths">
        {requestKind === "refactor" ? (
          <label>
            <span>{t("源目录", "Source root")}</span>
            <input
              aria-label={t("源目录", "Source root")}
              value={sourceRoot}
              onChange={(event) => setSourceRoot(event.target.value)}
            />
          </label>
        ) : null}
        {!showOffer && ["prd", "refactor"].includes(requestKind) ? (
          <label>
            <span>{t("目标目录", "Target root")}</span>
            <input
              aria-label={t("目标目录", "Target root")}
              value={targetRoot}
              onChange={(event) => setTargetRoot(event.target.value)}
            />
          </label>
        ) : null}
      </div>
      <div className="workflow-clarification-columns">
        <label>
          <span>{t("验收标准", "Acceptance")}</span>
          <textarea
            aria-label={t("验收标准", "Acceptance")}
            rows={4}
            value={acceptance}
            onChange={(event) => setAcceptance(event.target.value)}
          />
        </label>
        <label>
          <span>{t("约束条件", "Constraints")}</span>
          <textarea
            aria-label={t("约束条件", "Constraints")}
            rows={4}
            value={constraints}
            onChange={(event) => setConstraints(event.target.value)}
          />
        </label>
      </div>
    </div>
  );
  const foldFields = focused && questionBatch.length > 0;
  return (
    <section className={`workflow-clarification${focused ? " wf-intake" : ""}`} data-testid="workflow-clarification">
      {!focused && <div className="workflow-clarification-head">
        <div>
          <span className="eyebrow">Requirement revision</span>
          <strong>{requestStatus === "rejected" ? t("修订需求", "Revise requirements") : "Clarify request"}</strong>
        </div>
        <StatusBadge status={requestStatus} />
      </div>}
      {!foldFields && fields}
      {showOffer ? (
        <div className="wf-confirm" data-testid="workflow-input-confirmation">
          <h3>{t("确认需求与开发目录", "Confirm the requirements and target")}</h3>
          <div className="wf-confirm-row">
            <FileText size={18} aria-hidden="true" />
            <div>
              <strong>{t("使用当前需求清单", "Use the current requirements file")}</strong>
              <code>{offer.source}</code>
            </div>
          </div>
          <div className="wf-confirm-row">
            <Folder size={18} aria-hidden="true" />
            <div>
              <strong>{customTarget !== null || offer.target !== "." ? t("项目内的目标目录", "Target directory in this project")
                : t("当前项目根目录", "Current project root")}</strong>
              {customTarget !== null ? <input aria-label={t("目标目录", "Target root")} autoFocus value={customTarget}
                disabled={!!busyAction} onChange={e => setCustomTarget(e.target.value)} /> : <code>{offer.project}/{offer.target === "." ? "" : offer.target}</code>}
            </div>
            <button type="button" disabled={!!busyAction} onClick={() => {
              setCustomTarget(customTarget === null ? offer.target : null);
            }}><Pencil size={13} aria-hidden="true" />
              {customTarget !== null ? t("恢复默认", "Reset") : t("修改", "Change")}
            </button>
          </div>
          <div className="wf-confirm-actions">
            <button type="button" disabled={!!busyAction} onClick={() => setCustomAnswer(true)}>
              {t("改用文字回答", "Answer manually")}
            </button>
            <button type="button" className="primary" data-testid="workflow-confirm-inputs"
              disabled={!actionReady || !!busyAction || !objective.trim() || !intakeRef || (customTarget !== null && !customTarget.trim())}
              onClick={() => onClarify({
                ...clarificationPayload, target_root: customTarget?.trim() ?? offer.target,
                confirm_intake_digest: offer.digest, open_questions: [], confirm: true,
              })}>
              {busyAction ? t("正在准备…", "Preparing…") : t("确认并生成方案", "Confirm & prepare plan")}
              <ArrowRight size={15} aria-hidden="true" />
            </button>
          </div>
          <small><ShieldCheck size={14} aria-hidden="true" />{t("启动前仍需你审阅并批准方案", "You’ll review and approve the plan before it runs.")}</small>
        </div>
      ) : questionBatch.length ? (
        <AskUserQuestion
          renderHeader={focused ? (item, step, total) => (
            <header className="wf-question-heading" aria-live="polite">
              <div>
                <MessageCircleQuestion size={19} aria-hidden="true" />
                <strong>{t("需求澄清", "Clarification")}</strong>
                <span>{step} / {total}</span>
                <div className="ask-user-progress" aria-hidden="true">
                  {questionBatch.map((_, i) => <i key={i} className={i + 1 <= step ? "active" : ""} />)}
                </div>
              </div>
              <h3>{questionText(item.question)}</h3>
            </header>
          ) : undefined}
          requiredHint={focused ? <>
            <ShieldCheck size={15} aria-hidden="true" />
            {t("启动前仍需你确认", "You’ll review the plan before starting")}
          </> : undefined}
          busy={busyAction !== ""}
          disabled={!actionReady || !objective.trim()}
          onSubmit={(answers: AskUserQuestionAnswer[]) => onClarify({
            ...clarificationPayload,
            open_questions: remainingOpenQuestions,
            clarification_answers: answers
              .filter((answer) => !answer.skipped)
              .map((answer) => {
                const question = questionBatch.find((_, index) => `workflow-question-${index + 1}` === answer.questionId) || "";
                return { question, answer: deliveryChoice && question === deliveryQuestion ? answer.optionId : answer.answer };
              }),
            confirm: remainingOpenQuestions.length === 0,
          })}
          questions={questionBatch.map((question, index) => ({
            id: `workflow-question-${index + 1}`,
            header: t("确认需求", "Clarification"),
            ...(deliveryChoice && question === deliveryQuestion ? {
              question: t("此关联 Issue 验证后应如何交付？", "How should this follow-up Issue be delivered?"),
              allowOther: false,
              options: [
                { id: "report_only", label: t("仅生成验证报告", "Report only"),
                  description: t("不合并候选版本。", "Do not merge the candidate.") },
                { id: "ship_candidate", label: t("验证后人工批准本地合并", "Review before local merge"),
                  description: t("仅设置交付方式。启动和合并仍需分别批准。", "Starting and merging each require separate approval.") },
              ],
            } : { question: question === "Please provide target_root for prd."
              ? t("在哪个项目目录开发？", "Which project folder should be used?")
              : question === "Confirm the requirements source for prd."
                ? t("请确认需求来源。", "Confirm the requirements source.")
                : question.startsWith("独立产品验收需要对必测用户流程至少采样 3 次。")
                  ? question.replace("（p95_budget_ms）", "")
                  : question.startsWith("What p95 latency limit do you approve for the mandatory independent product journey ")
                    ? question.replace(" (p95_budget_ms)", "")
                    : question }),
            inputPlaceholder: t("输入你的回答…", "Type a concrete answer."),
            required: true,
          }))}
          requestId={[
            requestId,
            String(requirement.revision || ""),
            openQuestions.join("|"),
          ].join(":")}
          submitLabel={remainingOpenQuestions.length
            ? t("保存本轮回答", "Save answers")
            : t("保存并生成方案", "Save & prepare proposal")}
        />
      ) : (
        <div className="workflow-clarification-actions">
          {clarificationAnswerCount ? (
            <span>{t(`已记录 ${clarificationAnswerCount} 项决定`,
              clarificationAnswerCount === 1 ? "1 decision recorded" : `${clarificationAnswerCount} decisions recorded`)}</span>
          ) : null}
          <button
            className="icon-button primary"
            data-testid="workflow-save-prepare-proposal"
            disabled={!actionReady || busyAction !== "" || !objective.trim()}
            title={!actionReady ? actionState : "Save the revision and prepare its proposal"}
            type="button"
            onClick={() => onClarify({
              ...clarificationPayload,
              open_questions: [],
              confirm: true,
            })}
          >
            <Check aria-hidden="true" size={16} />
            {busyAction === "workflow-clarify" || busyAction === "workflow-prepare"
              ? "Preparing"
              : t("保存并生成方案", "Save & prepare proposal")}
          </button>
        </div>
      )}
      {offer && customAnswer && <button type="button" className="wf-confirm-return" disabled={!!busyAction}
        onClick={() => setCustomAnswer(false)}>{t("返回确认设置", "Back to suggested inputs")}</button>}
      {focused && (!actionReady || !objective.trim()) && (
        <p role="status">{!actionReady
          ? t("当前无法提交，请检查连接和操作权限。", "Check your connection and access before answering.")
          : t("请先填写需求目标。", "Enter an objective to continue.")}</p>
      )}
      {foldFields && <details className="wf-intake-edit">
        <summary>
          <FileText size={16} aria-hidden="true" />
          {t("查看与编辑需求", "View and edit requirements")}
          <ChevronDown size={16} aria-hidden="true" />
        </summary>
        {fields}
      </details>}
    </section>
  );
}

function multilineValues(value: string): string[] {
  return value
    .split("\n")
    .map((item) => item.trim())
    .filter(Boolean);
}

// Keep the exact question for submission. Only typeset identifiers in the visible copy.
function questionText(value: string) {
  const parts = value.match(/^(.+(?:[。！？]|[.!?]\s+))([^。！？?]+[？?])\s*$/su);
  if (!parts) return formatTokens(value);
  return <><span>{formatTokens(parts[1])}</span>{formatTokens(parts[2])}</>;
}

function formatTokens(value: string) {
  return value.split(/(`[^`\n]+`|\b[\w.-]+(?:\/[\w.-]+)+\b|\b[a-zA-Z]+(?:_\w+)+\b)/g)
    .map((part, index) => index % 2 ? <code key={index}>{part}</code> : part);
}
