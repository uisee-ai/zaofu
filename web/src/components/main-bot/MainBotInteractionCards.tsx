import { useEffect, useMemo, useState } from "react";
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
  Play,
  ShieldAlert,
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

function teamPatch(input: unknown): string {
  const { changes, kind, rawInput } = asRecord(input);
  if (Array.isArray(changes)) {
    return changes.map(change => {
      const { path, diff, kind } = asRecord(change);
      const dest = text(asRecord(kind).move_path) || text(asRecord(kind).movePath);
      return [text(path) + (dest ? " → " + dest : ""), text(asRecord(kind).type), text(diff)].join("\n");
    }).join("\n\n");
  }
  const raw = asRecord(rawInput);
  if (kind === "edit" && text(raw.Path) && typeof raw.Content === "string") return text(raw.Path) + "\n" + raw.Content;
  return "";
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
    return {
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
  const scope = p.scope ?? params.scope;
  const acceptance = p.acceptance ?? params.acceptance;
  if (Array.isArray(scope) && scope.length) rows.push(["Scope", scope.join(", ")]);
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
  busy,
  error,
  onSubmit,
  onPreviewWorkflow,
}: {
  item: MainBotAskUserCardItem;
  prdTitle?: string;
  busy: boolean;
  error: string;
  onSubmit: (response: Record<string, unknown>) => Promise<void>;
  onPreviewWorkflow?: (target: MainBotWorkflowPreviewTarget) => void;
}) {
  const { t } = useUiPreferences();
  const { interaction } = item;
  const req = asRecord(interaction.request);
  const subjectType = text(req.subject_type);
  const isWorkflowPlan = subjectType === "task_workflow";
  const questions = useMemo(() => normalizeWebChatQuestions(interaction), [interaction]);
  const [step, setStep] = useState(0);
  const [draft, setDraft] = useState<WebChatInteractionDraft>(() => {
    const initial = emptyInteractionDraft();
    for (const q of questions) {
      const recOpt = q.options.find((o) => o.recommended) || (isWorkflowPlan ? q.options.find(o => optionRouteMeta(req, o.id).routeId) : undefined);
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
  const question = prdTitle ? t("Choose a workflow for {title}").replace("{title}", prdTitle)
    : currentQuestion.question || heading;
  const reason = prdTitle ? t("Previewing a route does not start it. You can switch routes or decide later.") : text(req.reason);
  const workflowPreview = isWorkflowPlan && !!pickedMeta.routeId && !!onPreviewWorkflow;

  return (
    <div
      className={`mb-interaction-card ${isWorkflowPlan ? "mb-interaction-workflow" : "mb-interaction-plan"}`}
      role="region"
      aria-label={heading}
      data-testid={isWorkflowPlan ? "mb-workflow-plan-card" : "mb-ask-user-card"}
      data-interaction-id={interaction.interaction_id}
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
                  const nextIds = currentQuestion.multiSelect
                    ? selected
                      ? currentAns.optionIds.filter((id) => id !== opt.id)
                      : [...currentAns.optionIds, opt.id]
                    : [opt.id];
                  setAnswer(currentQuestion.id, nextIds, currentAns.text);
                }}
              >
                <Icon size={15} className="mb-plan-option-icon" />
                <span className="mb-plan-option-body">
                  <span className="mb-plan-option-top">
                    <strong>{label}</strong>
                    {opt.recommended && <span className="mb-pill-recommended">{t("Recommended")}</span>}
                    {meta.routeId && !label.includes(meta.routeId) && <span className="mono mb-pill-route">{meta.routeId}</span>}
                  </span>
                  {description && <small className="mb-plan-option-desc">{description}</small>}
                </span>
              </button>
            );
          })}

          {currentQuestion.allowOther && !prdTitle && (
            <button
              type="button"
              role={currentQuestion.multiSelect ? "checkbox" : "radio"}
              aria-checked={currentAns.optionIds.includes("other")}
              disabled={busy}
              className={`mb-plan-option ${currentAns.optionIds.includes("other") ? "selected" : ""}`}
              data-testid="mb-plan-option-other"
              onClick={() => {
                const nextIds = currentQuestion.multiSelect
                  ? currentAns.optionIds.includes("other")
                    ? currentAns.optionIds.filter((id) => id !== "other")
                    : [...currentAns.optionIds, "other"]
                  : ["other"];
                setAnswer(currentQuestion.id, nextIds, currentAns.text);
              }}
            >
              {currentAns.optionIds.includes("other") ? (
                <CheckCircle2 size={15} className="mb-plan-option-icon" />
              ) : (
                <Circle size={15} className="mb-plan-option-icon" />
              )}
              <span className="mb-plan-option-body">
                <strong>{t("Other")}</strong>
                <small className="mb-plan-option-desc">{t("Provide a custom answer")}</small>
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
            placeholder={t("Type your answer…")}
            value={currentAns.text}
            onChange={(e) => setAnswer(currentQuestion.id, currentAns.optionIds, e.target.value)}
          />
        )}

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
          <button type="button" className="mb-btn-primary mb-btn-sm" data-testid="mb-preview-workflow-btn"
            disabled={busy} onClick={() => onPreviewWorkflow({
              planKey: item.key, optionId: pickedId, routeId: pickedMeta.routeId,
              taskId: pickedMeta.taskId, objective: pickedMeta.objective, parameters: pickedMeta.parameters,
              configDigest: pickedMeta.configDigest, title: heading,
            })}>
            <Eye size={13} /> {t("Preview Workflow")}
          </button>
        ) : (
          <button
            type="button"
            className="mb-btn-primary mb-btn-sm"
            data-testid="mb-plan-submit-btn"
            disabled={busy || !allAnswered}
            onClick={() => void onSubmit(buildQuestionResponse(draft, questions))}
          >
            <Check size={13} />
            {busy ? t("Confirming…") : pickedId === "defer-route" ? t("Hold for now") : t("Submit Answer")}
          </button>
        )}
        {!isWorkflowPlan && (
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
  controller, prdTitle, projectId,
}: {
  projectId?: string;
  prdTitle?: string;
  controller: MainBotInteractionController;
}) {
  const { t } = useUiPreferences();
  const [declineWordsMap, setDeclineWordsMap] = useState<Record<string, string>>({});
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
    onPreviewWorkflow,
  } = controller;

  return (
    <>
      {lastReceipt && (
        <div className="mb-receipt-banner" role="status" data-testid="mb-action-receipt-banner">
          <CheckCircle2 size={14} className="mb-receipt-icon" />
          <span className="mb-receipt-text">{lastReceipt.summary}</span>
          {lastReceipt.targetPage && onOpenPage && (
            <button
              type="button"
              className="mb-btn-ghost mb-btn-sm"
              data-testid="mb-receipt-jump-btn"
              onClick={() => lastReceipt.targetPage === "workflows" && lastReceipt.requestId
                ? openChatWorkflow(onOpenPage, lastReceipt.requestId, lastReceipt.runId)
                : onOpenPage(lastReceipt.targetPage!)}
            >
              {lastReceipt.targetPage === "workflows"
                ? t("View Workflows")
                : lastReceipt.targetPage === "delivery"
                  ? "View Delivery"
                  : lastReceipt.targetPage === "board"
                    ? "View Tasks"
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
          key={item.key}
          item={item}
          busy={busyKey === item.key}
          error={errorsByKey[item.key] || ""}
          onSubmit={(res) => onAnswerAskUser(item, res)}
          onPreviewWorkflow={onPreviewWorkflow}
        />
      ))}

      {proposalItems.map((prop) => {
        const isWf = prop.action === "workflow-start" || prop.action === "task-workflow-start";
        const canPreview = isWf && onPreviewWorkflow && (text(prop.payload.route_id) || text(prop.payload.request_id));
        const rows = proposalDetailRows(prop);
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
                  ? isWf
                    ? "Launching…"
                    : "Applying…"
                  : isWf
                    ? t("Approve & Start Workflow")
                    : "Approve & Execute"}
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
        const toolName = text(req.tool) || inter.kind || "tool_approval";
        const provider = req.origin === "provider_tool";
        const key = `tool:${inter.interaction_id}:${inter.revision}`;
        const busy = busyKey === key;
        const err = errorsByKey[key] || "";
        const card = {
          className: "mb-approval-card",
          role: "region",
          "aria-label": t("Approval required"),
          "data-recovery-id": inter.interaction_id,
          "data-recovery-revision": inter.revision,
          "data-recovery-digest": inter.request_digest || "",
          "data-testid": `mb-approval-card-${inter.interaction_id}`,
        };
        const file = projectWriteInput(req);
        if (file && projectId) {
          return (
            <div key={JSON.stringify([projectId, key, inter.request_digest])} {...card}>
              <ProjectWriteApproval
                input={file} projectId={projectId} workspace={text(req.workspace) || projectId}
                backend={text(req.backend)} busy={busy} error={err}
                onDecision={(decision, words) => onAnswerToolApproval(inter, decision, words)}
              />
            </div>
          );
        }
        const patch = provider && text(req.team_member) ? teamPatch(req.input) : "";
        const command = provider ? JSON.stringify(req.input, null, 2)
          : text(req.command) || text(req.summary) || text(req.question);
        const declineWords = declineWordsMap[inter.interaction_id] ?? "";
        return (
          <div key={key} {...card}>
            <div className="mb-approval-head">
              <span className="mb-approval-badge">
                <ShieldAlert size={14} /> {t("Approval required")}
              </span>
              <span className="mono mb-approval-tool">
                {[text(req.team_member), text(req.team_branch), text(req.backend), text(req.workspace), toolName].filter(Boolean).join(" · ")}
              </span>
            </div>
            {patch ? <>
              <pre className="mb-approval-cmd mono">{patch}</pre>
              <details><summary>{t("Details")}</summary><pre className="mb-approval-cmd mono">{command}</pre></details>
            </> : command && <pre className="mb-approval-cmd mono">{command}</pre>}
            {err && (
              <div className="mb-interaction-error" role="alert">
                <AlertTriangle size={13} /> {err}
              </div>
            )}
            <div className="mb-approval-actions">
              <button
                type="button"
                className="mb-btn-primary mb-btn-sm"
                data-testid="mb-approve-once-btn"
                disabled={busy}
                onClick={() => void onAnswerToolApproval(inter, "allow_once")}
              >
                <Check size={12} /> {t("Allow once")}
              </button>
              {(!provider || req.session_allowed === true) && (
                <button
                  type="button"
                  className="mb-btn-ghost mb-btn-sm"
                  data-testid="mb-approve-session-btn"
                  disabled={busy}
                  onClick={() => void onAnswerToolApproval(inter, "allow_session")}
                >
                  <Sparkles size={12} /> {provider ? t("Same inputs this session") : t("Allow session")}
                </button>
              )}
              <div className="mb-decline-inline">
                <input
                  type="text"
                  className="mb-inline-input"
                  data-testid="mb-decline-words-input"
                  placeholder={t("Decline with instructions (optional)…")}
                  value={declineWords}
                  onChange={(e) =>
                    setDeclineWordsMap((prev) => ({
                      ...prev,
                      [inter.interaction_id]: e.target.value,
                    }))
                  }
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void onAnswerToolApproval(inter, "decline", declineWords);
                    }
                  }}
                />
                <button
                  type="button"
                  className="mb-btn-danger-ghost mb-btn-sm"
                  data-testid="mb-decline-btn"
                  disabled={busy}
                  onClick={() => void onAnswerToolApproval(inter, "decline", declineWords)}
                >
                  {t("Decline")}
                </button>
              </div>
            </div>
          </div>
        );
      })}
    </>
  );
}
