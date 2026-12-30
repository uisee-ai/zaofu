import { DecisionAdvice, DecisionSteps, DecisionConfirmation } from "../webchat/DecisionReview";
import { taskCreationImpact } from "../agent-session/previewRegistry";
import { prepareChatPlan, previewChatPlan } from "./prepareChatPlan";
import type { ChatWorkflowScope } from "./mainBotWorkflowModel";
import { useTeamText } from "./useAgentTeam";
import "./ChatDecisions.css";
import { ToolApprovalCard } from "./ToolApprovalCard";
import { useEffect, useMemo, useRef, useState } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import {
  AlertTriangle,
  ArrowUpRight,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Circle,
  Eye,
  GitBranch,
  HelpCircle,
  Layers,
  Play,
  Sparkles,
  Square,
  SquareCheckBig,
  X,
} from "lucide-react";
import {
  buildQuestionResponse,
  emptyInteractionDraft,
  isQuestionAnswered,
  normalizeWebChatQuestions,
  questionAnswer,
  selectQuestionOption,
  type WebChatInteractionDraft,
} from "../webchat/webChatInteractionModel";
import type {
  MainBotActionProposalCardItem,
  MainBotAskUserCardItem,
  MainBotInteractionController,
} from "./useMainBotInteractions";
import type { MainBotWorkflowPreviewTarget } from "./types";
import { ProjectWriteApproval, projectWriteInput } from "./ProjectWriteApproval";
import { openChatWorkflow } from "./mainBotWorkflowModel";

function asRecord(val: unknown): Record<string, unknown> {
  return val && typeof val === "object" && !Array.isArray(val)
    ? (val as Record<string, unknown>)
    : {};
}

function text(val: unknown): string {
  return typeof val === "string" ? val.trim() : "";
}

function optionRouteMeta(
  req: Record<string, unknown>,
  optionId: string,
): {
  routeId: string;
  submitAction: string;
  taskId: string;
  mode: string;
  objective: string;
  parameters: Record<string, unknown>;
  configDigest: string;
  models?: string;
  roster?: string[];
  moderator?: string;
  discussionMode?: string;
} {
  const pools: unknown[] = [];
  if (Array.isArray(req.options)) pools.push(...req.options);
  if (Array.isArray(req.questions)) {
    for (const q of req.questions) {
      const qRec = asRecord(q);
      if (Array.isArray(qRec.options)) pools.push(...qRec.options);
    }
  }
  for (const item of pools) {
    const rec = asRecord(item);
    const id = text(rec.id) || text(rec.value) || text(rec.label);
    if (id !== optionId) continue;
    const effect = asRecord(rec.effect);
    const payload = asRecord(effect.payload ?? rec.submit_payload ?? rec.payload);
    const details = asRecord(rec.submit_details);
    const profiles = details.profiles;
    return {
      roster: Array.isArray(details.members)
        ? details.members.map(row => text(asRecord(row).role) || text(asRecord(row).member_id)).filter(Boolean)
        : undefined,
      moderator: text(details.moderator_member_id),
      discussionMode: text(details.product_mode),
      models: Array.isArray(profiles)
        ? [...new Set(profiles.map((row) => text(asRecord(row).model)).filter(Boolean))].join(", ")
        : undefined,
      routeId: text(payload.route_id) || text(rec.route_id),
      submitAction: text(effect.action) || text(rec.submit_action) || text(req.submit_action),
      taskId: text(payload.task_id) || text(req.task_id),
      mode: (text(effect.mode) || text(rec.submit_mode) || text(req.submit_mode)).toLowerCase(),
      objective: text(payload.objective),
      parameters: asRecord(payload.parameters),
      configDigest: text(payload.config_digest) || text(req.config_digest),
    };
  }
  return { routeId: "", submitAction: text(req.submit_action), taskId: text(req.task_id), mode: "", objective: "", parameters: {}, configDigest: text(req.config_digest) };
}

function proposalDetailRows(item: MainBotActionProposalCardItem): Array<[string, string]> {
  const rows: Array<[string, string]> = [];
  const p = item.payload;
  const routeId = text(p.route_id);
  const taskId = text(p.task_id);
  const objective = text(p.objective);
  const title = text(p.title);
  const templateId = text(p.template_id);
  if (routeId) rows.push(["Route", routeId]);
  if (taskId) rows.push(["Task", taskId]);
  if (title && title !== item.title) rows.push(["Title", title]);
  if (objective) rows.push(["Objective", objective]);
  if (templateId) rows.push(["Template", templateId]);
  if (typeof p.priority === "number") rows.push(["Priority", `P${p.priority}`]);
  const params = asRecord(p.parameters);
  const scope = item.action === "create-task" ? asRecord(p.contract).scope : p.scope ?? params.scope;
  const acceptance = p.acceptance ?? params.acceptance;
  if (Array.isArray(scope) && scope.length) rows.unshift(["Scope", scope.join(", ")]);
  if (Array.isArray(acceptance) && acceptance.length) rows.push(["Acceptance", acceptance.join(" · ")]);
  const paramKeys = Object.keys(params).filter(key => key !== "scope" && key !== "acceptance");
  if (paramKeys.length) {
    rows.push(["Parameters", paramKeys.map((k) => `${k}=${String(params[k])}`).join(", ")]);
  }
  if (item.reason) rows.push(["Reason", item.reason]);
  return rows.slice(0, 6);
}

function AskUserPlanCard({
  item,
  prdTitle,
  planScope,
  busy: pending,
  error,
  onSubmit,
  onPreviewWorkflow,
}: {
  item: MainBotAskUserCardItem;
  prdTitle?: string;
  planScope?: ChatWorkflowScope;
  busy: boolean;
  error: string;
  onSubmit: (response: Record<string, unknown>) => Promise<void>;
  onPreviewWorkflow?: (target: MainBotWorkflowPreviewTarget) => void;
}) {
  const { t } = useUiPreferences();
  const { interaction } = item;
  const l = useTeamText();
  const [preparing, setPreparing] = useState(false);
  const [prepareError, setPrepareError] = useState("");
  const flight = useRef<AbortController>();
  const busy = pending || preparing;
  const identity = JSON.stringify([planScope, item.key, interaction.revision, interaction.request_digest]);
  useEffect(() => {
    setPreparing(false);
    setPrepareError("");
    return () => { flight.current?.abort(); flight.current = undefined; };
  }, [identity]);
  const req = asRecord(interaction.request);
  const subjectType = text(req.subject_type);
  const isWorkflowPlan = subjectType === "task_workflow";
  const questions = useMemo(() => normalizeWebChatQuestions(interaction), [interaction]);
  const [step, setStep] = useState(0);
  const [reviewing, setReviewing] = useState(false);
  const [draft, setDraft] = useState<WebChatInteractionDraft>(() => {
    const initial = emptyInteractionDraft();
    for (const q of questions) {
      const recOpt = q.options.find((o) => o.recommended);
      if (recOpt) {
        initial.answers[q.id] = { optionIds: [recOpt.id], text: "" };
      }
    }
    return initial;
  });

  useEffect(() => {
    setStep((cur) => Math.min(cur, Math.max(questions.length - 1, 0)));
  }, [questions.length]);

  const currentQuestion = questions[Math.min(step, Math.max(questions.length - 1, 0))];
  const allAnswered = questions.length > 0 && questions.every((q) => isQuestionAnswered(draft, q));
  const heading = text(req.header) || text(req.title) || (isWorkflowPlan ? "Workflow Route Match" : "Input required");
  const taskId = text(req.task_id);

  const setAnswer = (qId: string, optionIds: string[], freeText: string) => {
    setReviewing(false);
    setPrepareError("");
    setDraft((prev) => ({
      ...prev,
      answers: {
        ...prev.answers,
        [qId]: { optionIds, text: freeText },
      },
    }));
  };

  if (!currentQuestion) return null;
  const currentAns = questionAnswer(draft, currentQuestion.id);
  const pickedId = currentAns.optionIds[0] || "";
  const pickedMeta = optionRouteMeta(req, pickedId);
  const createsChannel = subjectType === "channel_setup" && !!pickedId && pickedId !== "other"
    && pickedMeta.submitAction === "channel-create-and-start";
  const question = prdTitle ? t("Choose a workflow for {title}").replace("{title}", prdTitle)
    : currentQuestion.question || heading;
  const fullReason = prdTitle ? t("Previewing a route does not start it. You can switch routes or decide later.") : text(req.reason);
  const workflowPreview = isWorkflowPlan && !!pickedMeta.routeId && !!onPreviewWorkflow;
  const route = { planKey: item.key, optionId: pickedId, routeId: pickedMeta.routeId,
    taskId: pickedMeta.taskId, objective: pickedMeta.objective, parameters: pickedMeta.parameters,
    configDigest: pickedMeta.configDigest, title: heading };
  const canPrepare = workflowPreview && planScope && questions.length === 1 && !currentQuestion.multiSelect
    && !!taskId && pickedMeta.taskId === taskId && /^delivery:prd(?::|$)/.test(pickedMeta.routeId)
    && !prepareError;
  const reason = canPrepare
    ? l("先生成方案，审核后再启动。", "Review the generated plan before starting.") : fullReason;
  async function prepare() {
    if (!planScope || !onPreviewWorkflow || !canPrepare || busy || flight.current) return;
    const control = new AbortController();
    flight.current = control;
    setPreparing(true);
    try {
      const preview = await previewChatPlan(planScope.projectId, route);
      if (control.signal.aborted) return;
      const requestId = await prepareChatPlan(planScope, route, preview);
      if (!control.signal.aborted) onPreviewWorkflow({ ...route, requestId });
    } catch (err) {
      if (!control.signal.aborted) setPrepareError(err instanceof Error ? err.message : String(err));
    } finally {
      if (!control.signal.aborted) {
        flight.current = undefined;
        setPreparing(false);
      }
    }
  }

  return (
    <div
      className={`mb-interaction-card ${isWorkflowPlan ? "mb-interaction-workflow" : "mb-interaction-plan"}`}
      role="region"
      aria-label={heading}
      data-testid={isWorkflowPlan ? "mb-workflow-plan-card" : "mb-ask-user-card"}
      data-interaction-id={interaction.interaction_id}
      data-request-event={text(req.request_event_id) || undefined}
      data-request-revision={Number(req.revision || interaction.revision || 1)}
      data-recovery-id={interaction.interaction_id}
      data-recovery-revision={interaction.revision}
      data-recovery-digest={interaction.request_digest || ""}
      data-subject-type={subjectType || "ask_user"}
    >
      <div className="mb-approval-head">
        <span className="mb-interaction-badge">
          {isWorkflowPlan ? <GitBranch size={13} /> : <HelpCircle size={13} />}
          {isWorkflowPlan ? t("Workflow Route Match") : heading}
        </span>
        <div className="mb-interaction-meta">
          {createsChannel && pickedMeta.models && <span className="mono mb-approval-tool">{pickedMeta.models}</span>}
          {taskId && <span className="mono mb-approval-tool">{taskId}</span>}
          {questions.length > 1 && (
            <span className="mb-muted">
              {step + 1} / {questions.length}
            </span>
          )}
        </div>
      </div>

      <div className="mb-interaction-question">
        <p>{question}</p>
        {reason && <small className="mb-muted">{reason}</small>}
      </div>

      <DecisionAdvice question={currentQuestion} />
      {currentQuestion.options.length > 0 && (
        <div
          className="mb-plan-options"
          role={currentQuestion.multiSelect ? "group" : "radiogroup"}
          aria-label={question}
        >
          {currentQuestion.options.map((opt) => {
            const selected = currentAns.optionIds.includes(opt.id);
            const meta = optionRouteMeta(req, opt.id);
            const defer = opt.id === "defer-route";
            const delivery = prdTitle && meta.routeId.startsWith("delivery:prd");
            const research = prdTitle && meta.routeId === "research:fixed";
            const label = defer ? t("Hold for now") : delivery ? t("Implement the approved requirements")
              : research ? t("Research first") : opt.label;
            const description = defer ? t("Keep this task and choose a workflow later.")
              : delivery ? t("Use the approved scope to plan the work, implement changes and verify acceptance criteria.")
              : research ? t("Investigate the requirements and risks in parallel, then summarize the findings.") : opt.description;
            const Icon = currentQuestion.multiSelect
              ? selected
                ? SquareCheckBig
                : Square
              : selected
                ? CheckCircle2
                : Circle;
            return (
              <button
                key={opt.id}
                type="button"
                role={currentQuestion.multiSelect ? "checkbox" : "radio"}
                aria-checked={selected}
                disabled={busy}
                className={`mb-plan-option ${selected ? "selected" : ""}`}
                data-testid={`mb-plan-option-${opt.id}`}
                data-route-id={meta.routeId || undefined}
                data-option-id={opt.id}
                data-submit-action={meta.submitAction || undefined}
                onClick={() => {
                  setAnswer(currentQuestion.id, selectQuestionOption(currentAns.optionIds, opt.id, currentQuestion.multiSelect), "");
                }}
              >
                <Icon size={15} className="mb-plan-option-icon" />
                <span className="mb-plan-option-body">
                  <span className="mb-plan-option-top">
                    <strong>{label}</strong>
                    {opt.recommended && <span className="mb-pill-recommended">{t("Recommended")}</span>}
                    {meta.routeId && !label.includes(meta.routeId) && <span className="mono mb-pill-route">{meta.routeId}</span>}
                  </span>
                  {subjectType === "channel_setup" && meta.roster?.length ? (
                    <small className="mb-plan-option-desc" data-testid="mb-channel-roster">
                      {meta.discussionMode && <>{meta.discussionMode} · </>}
                      {meta.moderator && <>{l("主持人", "Moderator")} {meta.moderator} · </>}
                      {l("实际成员", "Members")} ({meta.roster.length})<br />
                      {meta.roster.join(" · ")}
                    </small>
                  ) : description && <small className="mb-plan-option-desc">{description}</small>}
                </span>
              </button>
            );
          })}

          {currentQuestion.allowOther && (
            <button
              type="button"
              role={currentQuestion.multiSelect ? "checkbox" : "radio"}
              aria-checked={currentAns.optionIds.includes("other")}
              disabled={busy}
              className={`mb-plan-option ${currentAns.optionIds.includes("other") ? "selected" : ""}`}
              data-testid="mb-plan-option-other"
              onClick={() => {
                setAnswer(currentQuestion.id, ["other"], currentAns.text);
              }}
            >
              {currentAns.optionIds.includes("other") ? (
                <CheckCircle2 size={15} className="mb-plan-option-icon" />
              ) : (
                <Circle size={15} className="mb-plan-option-icon" />
              )}
              <span className="mb-plan-option-body">
                <strong>{l("其他方向", "Other direction")}</strong>
                <small className="mb-plan-option-desc">{l("描述你希望 Agent 拟定的方案。", "Describe the direction for the agent to develop.")}</small>
              </span>
            </button>
          )}
        </div>
      )}

      {currentQuestion.allowOther
        && (!currentQuestion.options.length || currentAns.optionIds.includes("other")) && (
          <textarea
            className="mb-inline-textarea"
            rows={2}
            disabled={busy}
            aria-label={question}
            placeholder={t("Type your answer…")}
            value={currentAns.text}
            onChange={(e) => setAnswer(currentQuestion.id, currentAns.optionIds, e.target.value)}
          />
        )}

      <DecisionSteps question={currentQuestion} selected={currentAns.optionIds} />
      {reviewing && <DecisionConfirmation questions={questions} draft={draft} revision={interaction.revision}
        onEdit={() => setReviewing(false)} disabled={busy}
        action={prdTitle && pickedId === "defer-route" ? pickedId : pickedMeta.submitAction} mode={pickedMeta.mode}
        onConfirm={() => void onSubmit(buildQuestionResponse(draft, questions))} />}

      {prepareError && <div className="mb-interaction-error" role="alert">{prepareError}</div>}
      {error && (
        <div className="mb-interaction-error" role="alert">
          <AlertTriangle size={13} /> {error}
        </div>
      )}

      <div className="mb-approval-actions">
        {questions.length > 1 && step > 0 && (
          <button
            type="button"
            className="mb-btn-ghost mb-btn-sm"
            disabled={busy}
            onClick={() => setStep((s) => Math.max(0, s - 1))}
          >
            <ChevronLeft size={13} /> {t("Back")}
          </button>
        )}
        {questions.length > 1 && step < questions.length - 1 ? (
          <button
            type="button"
            className="mb-btn-primary mb-btn-sm"
            disabled={busy || !isQuestionAnswered(draft, currentQuestion)}
            onClick={() => setStep((s) => Math.min(questions.length - 1, s + 1))}
          >
            {t("Next")} <ChevronRight size={13} />
          </button>
        ) : workflowPreview ? (
          <>
            {canPrepare && <button type="button" className="mb-btn-primary" data-testid="mb-prepare-inline"
              disabled={busy} onClick={() => void prepare()}>
              <Layers size={15}/>{preparing ? l("正在生成…","Preparing…") : l("生成并审核方案","Prepare and review")}
            </button>}
            <button type="button" className={canPrepare ? "mb-btn-ghost" : "mb-btn-primary"}
              data-testid="mb-preview-workflow-btn" disabled={busy} onClick={() => onPreviewWorkflow(route)}>
              <Eye size={15}/>{t("Preview Workflow")}
            </button>
          </>
        ) : (
          <button
            type="button"
            className="mb-btn-primary mb-btn-sm"
            data-testid="mb-plan-submit-btn"
            disabled={busy || !allAnswered || reviewing}
            onClick={() => setReviewing(true)}
          >
            <Check size={13} />
            {busy ? t("Confirming…") : pickedId === "defer-route" ? t("Hold for now")
              : createsChannel ? l("审阅建群方案", "Review channel setup") : l("审阅答案", "Review answer")}
          </button>
        )}
        {!isWorkflowPlan && !reviewing && (
          <button
            type="button"
            className="mb-btn-ghost mb-btn-sm"
            disabled={busy}
            onClick={() => void onSubmit({ answer: "", skipped: true })}
          >
            {t("Skip")}
          </button>
        )}
      </div>
    </div>
  );
}

export function MainBotInteractionCards({
  controller, prdTitle, projectId, planScope,
}: {
  projectId?: string;
  prdTitle?: string;
  planScope?: ChatWorkflowScope;
  controller: MainBotInteractionController;
}) {
  const { t } = useUiPreferences();
  const l = useTeamText();
  const {
    askUserItems,
    proposalItems,
    toolApprovalItems,
    busyKey,
    errorsByKey,
    lastReceipt,
    dismissReceipt,
    onAnswerToolApproval,
    onAnswerAskUser,
    onApproveProposal,
    onRejectProposal,
    onOpenPage,
    onOpenTask,
    onPreviewWorkflow,
  } = controller;
  const createdTask = lastReceipt?.targetPage === "board" && onOpenTask ? lastReceipt.taskId : undefined;

  return (
    <>
      {lastReceipt && (
        <div className="mb-receipt-banner" role={lastReceipt.warning ? "alert" : "status"} data-testid="mb-action-receipt-banner">
          {lastReceipt.warning ? <AlertTriangle size={14} className="mb-receipt-icon" />
            : <CheckCircle2 size={14} className="mb-receipt-icon" />}
          <span className="mb-receipt-text">{lastReceipt.summary}</span>
          {lastReceipt.action === "create-task" && lastReceipt.requestId && onOpenPage && (
            <button type="button" className="mb-btn-ghost mb-btn-sm"
              onClick={() => openChatWorkflow(onOpenPage, lastReceipt.requestId!)}>
              {t("View Workflows")} <ArrowUpRight size={12} />
            </button>
          )}
          {lastReceipt.targetPage && onOpenPage && (
            <button
              type="button"
              className="mb-btn-ghost mb-btn-sm"
              data-testid="mb-receipt-jump-btn"
              onClick={() => {
                if (createdTask) onOpenTask?.(createdTask);
                else if (lastReceipt.targetPage === "workflows" && lastReceipt.requestId) {
                  openChatWorkflow(onOpenPage, lastReceipt.requestId, lastReceipt.runId);
                } else onOpenPage(lastReceipt.targetPage!);
              }}
            >
              {lastReceipt.targetPage === "workflows"
                ? t("View Workflows")
                : lastReceipt.targetPage === "board"
                  ? (createdTask ? t("View task") : "View Tasks")
                  : "View Channels"}
              <ArrowUpRight size={12} />
            </button>
          )}
          <button
            type="button"
            className="mb-icon-btn"
            aria-label={t("Dismiss receipt")}
            onClick={dismissReceipt}
          >
            <X size={12} />
          </button>
        </div>
      )}

      {askUserItems.map((item) => (
        <AskUserPlanCard
          prdTitle={prdTitle}
          key={JSON.stringify([planScope, item.key, item.interaction.request_digest])}
          item={item}
          busy={busyKey === item.key}
          error={errorsByKey[item.key] || ""}
          onSubmit={(res) => onAnswerAskUser(item, res)}
          planScope={planScope}
          onPreviewWorkflow={onPreviewWorkflow}
        />
      ))}

      {proposalItems.map((prop) => {
        const isWf = prop.action === "workflow-start" || prop.action === "task-workflow-start";
        const canPreview = isWf && onPreviewWorkflow && (text(prop.payload.route_id) || text(prop.payload.request_id));
        const preparing = prop.action === "idea-to-product";
        const impact = prop.action === "create-task" ? taskCreationImpact(prop.payload) : null;
        const rows = proposalDetailRows(prop);
        if (impact && prop.payload.prepare_workflow && !rows.some(([label]) => label === "Scope")) {
          rows.unshift(["Scope", l("未限定文件，轻量流程可能写入整个项目", "No file limit. A Light workflow may write across the project.")]);
        }
        if (impact?.version) rows.unshift(["Workflow version", impact.version]);
        if (impact?.description) rows.unshift(["Execution mode", t(impact.description)]);
        const busy = busyKey === prop.key;
        const err = errorsByKey[prop.key] || "";
        return (
          <div
            key={prop.key}
            className={`mb-interaction-card ${isWf ? "mb-interaction-workflow" : "mb-interaction-proposal"}`}
            role="region"
            aria-label={isWf ? t("Start Workflow Proposal") : t("Action Proposal")}
            data-testid={isWf ? "mb-workflow-start-proposal" : "mb-action-proposal-card"}
            data-action={prop.action}
            data-request-event={prop.proposalEventId || undefined}
            data-request-revision={prop.revision || 1}
            data-proposal-event-id={prop.proposalEventId || undefined}
            data-recovery-id={prop.linkedInteraction?.interaction_id || prop.proposalEventId}
            data-recovery-revision={prop.linkedInteraction?.revision || prop.revision || 1}
            data-recovery-digest={prop.linkedInteraction?.request_digest || prop.digest || ""}
          >
            <div className="mb-approval-head">
              <span className="mb-interaction-badge">
                {isWf ? <Play size={13} /> : <Sparkles size={13} />}
                {isWf ? t("Ready to Launch Workflow") : t("Proposed Action")}
              </span>
              <span className="mono mb-approval-tool">{prop.action}</span>
            </div>

            {prop.title && prop.title !== prop.action && (
              <div className="mb-proposal-title">{prop.title}</div>
            )}

            {rows.length > 0 && (
              <dl className="mb-proposal-dl">
                {rows.map(([label, val]) => (
                  <div key={label} className="mb-proposal-row">
                    <dt>{t(label)}</dt>
                    <dd className={label === "Route" || label === "Task" ? "mono" : ""}>{val}</dd>
                  </div>
                ))}
              </dl>
            )}

            {!prop.valid && prop.validationError && (
              <div className="mb-interaction-error" role="alert">
                <AlertTriangle size={13} /> {prop.validationError}
              </div>
            )}
            {err && (
              <div className="mb-interaction-error" role="alert">
                <AlertTriangle size={13} /> {err}
              </div>
            )}

            <div className="mb-approval-actions">
              {!canPreview && <button
                type="button"
                className="mb-btn-primary mb-btn-sm"
                data-testid={isWf ? "mb-launch-workflow-btn" : "mb-approve-proposal-btn"}
                disabled={busy || !prop.valid}
                onClick={() => void onApproveProposal(prop)}
              >
                {isWf ? <Play size={12} /> : <Check size={12} />}
                {busy
                  ? preparing ? l("正在准备…", "Preparing…") : isWf
                    ? "Launching…"
                    : "Applying…"
                  : isWf
                    ? t("Approve & Start Workflow")
                    : preparing ? l("准备工作流", "Prepare workflow")
                    : impact ? t(impact.confirm) : "Approve & Execute"}
              </button>}
              {canPreview && onPreviewWorkflow && (
                <button
                  type="button"
                  className="mb-btn-primary mb-btn-sm"
                  data-testid="mb-proposal-preview-workflow-btn"
                  disabled={busy}
                  onClick={() =>
                    onPreviewWorkflow({
                      proposalKey: prop.key,
                      routeId: text(prop.payload.route_id),
                      taskId: text(prop.payload.task_id),
                      objective: text(prop.payload.objective),
                      parameters: asRecord(prop.payload.parameters),
                      configDigest: text(prop.payload.config_digest),
                      requestId: text(prop.payload.request_id),
                      title: prop.title,
                    })
                  }
                >
                  <Eye size={12} /> {t("Preview Workflow")}
                </button>
              )}
              <button
                type="button"
                className="mb-btn-danger-ghost mb-btn-sm"
                data-testid="mb-reject-proposal-btn"
                disabled={busy}
                onClick={() => void onRejectProposal(prop)}
              >
                {t("Dismiss")}
              </button>
            </div>
          </div>
        );
      })}

      {toolApprovalItems.map((inter) => {
        const req = asRecord(inter.request);
        const key = `tool:${inter.interaction_id}:${inter.revision}`;
        const cardKey = JSON.stringify([projectId, key, inter.request_digest]);
        const busy = busyKey === key;
        const error = errorsByKey[key];
        const file = projectWriteInput(req);
        if (file && projectId) {
          return (
            <div key={cardKey} className="mb-approval-card" role="region" aria-label={t("Approval required")}
              data-recovery-id={inter.interaction_id} data-recovery-revision={inter.revision}
              data-recovery-digest={inter.request_digest || ""} data-testid={`mb-approval-card-${inter.interaction_id}`}>
              <ProjectWriteApproval
                input={file} projectId={projectId} workspace={text(req.workspace) || projectId}
                backend={text(req.backend)} busy={busy} error={error || ""}
                onDecision={(decision, words) => onAnswerToolApproval(inter, decision, words)}
              />
            </div>
          );
        }
        return <ToolApprovalCard key={cardKey} interaction={inter}
          busy={busy} error={error} answer={onAnswerToolApproval} />;
      })}
    </>
  );
}
