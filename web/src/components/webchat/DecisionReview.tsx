import { useEffect, useRef } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import { questionAnswer, type WebChatInteractionDraft, type WebChatQuestion } from "./webChatInteractionModel";
import "./DecisionReview.css";

function useDecisionText() {
  const { language } = useUiPreferences();
  return (zh: string, en: string) => language === "zh-CN" ? zh : en;
}

export function DecisionAdvice({ question }: { question: WebChatQuestion }) {
  const l = useDecisionText();
  if (!question.options.length) return null;
  const pick = question.options.find(option => option.recommended);
  const evidence = pick?.guidance?.evidence ?? [];
  const compare = question.options.filter(({ guidance: g }) => g && (g.fit || g.benefit || g.cost || g.evidence.length));
  return <section className="decision-review" aria-label={l("决策依据", "Decision guidance")}>
    <strong>{pick ? [pick.guidance?.source || l("原请求标记推荐", "Recommended in the request"), pick.label].join(" · ")
      : l("尚无推荐方向", "No recommendation")}</strong>
    {pick && !evidence.length && <small>{l("原请求未附推荐依据。", "The request includes no supporting evidence.")}</small>}
    {compare.length > 0 && <details><summary>{l("比较方案与依据", "Compare options and evidence")}</summary>
      <div className="decision-comparison">{compare.map(option => <div key={option.id}><b>{option.label}</b><dl>
        {[[l("适用条件", "When to choose"), option.guidance?.fit], [l("收益", "Benefit"), option.guidance?.benefit],
          [l("代价", "Cost"), option.guidance?.cost]].map(([label, value]) => value &&
            <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
        {!!option.guidance?.evidence.length && <div><dt>{l("依据", "Evidence")}</dt>
          <dd><ul>{option.guidance.evidence.map((line, i) => <li key={i}>{line}</li>)}</ul></dd></div>}
      </dl></div>)}</div>
    </details>}
  </section>;
}

export function DecisionSteps({ question, selected }: { question: WebChatQuestion; selected: string[] }) {
  const l = useDecisionText();
  if (selected.includes("other")) return <p className="decision-review">{l(
    "原话将交给 Agent 澄清或拟案。执行新方案需要另行确认。",
    "The agent will use your words to clarify or draft a plan. Executing a new plan requires separate approval.",
  )}</p>;
  return <>{question.options.filter(option => selected.includes(option.id)).map(({ id, guidance }) =>
    guidance && (guidance.steps.length > 0 || guidance.reconsider) && <div className="decision-review" key={id}>
      {guidance.steps.length > 0 && <><b>{l("后续步骤", "Next steps")}</b>
        <ol>{guidance.steps.map((line, i) => <li key={i}>{line}</li>)}</ol></>}
      {guidance.reconsider && <p>{l("改走条件", "Reconsider when")} · {guidance.reconsider}</p>}
    </div>)}</>;
}

export function DecisionConfirmation({ questions, draft, revision, action, mode, disabled, onEdit, onConfirm }: {
  questions: WebChatQuestion[]; draft: WebChatInteractionDraft; revision: number;
  action?: string; mode?: string; disabled: boolean; onEdit: () => void; onConfirm: () => void;
}) {
  const l = useDecisionText();
  const panel = useRef<HTMLElement>(null);
  useEffect(() => { panel.current?.focus(); }, []);
  const custom = questions.some(q => questionAnswer(draft, q.id).optionIds.includes("other"));
  const scope = custom ? l("仅请求澄清或拟案", "Request clarification or a draft only")
    : action === "defer-route" ? l("暂缓工作流选择，保留已批准的需求和任务", "Defer route selection and keep the approved PRD and task")
    : action && mode !== "continue" ? [mode === "propose" ? l("提交待审提案", "Create a proposal for review")
      : l("执行操作", "Apply action"), action].join(" · ") : l("记录答案并继续原对话", "Record the answer and continue the conversation");
  return <section ref={panel} tabIndex={-1} className="decision-review decision-confirm" aria-label={l("确认本次决定", "Confirm this decision")}>
    <strong>{l("审阅本次决定", "Review your decision")} · v{revision}</strong>
    <dl>{questions.map(q => {
      const answer = questionAnswer(draft, q.id);
      return <div key={q.id}><dt>{q.question}</dt><dd>{answer.optionIds.includes("other") || !q.options.length
        ? answer.text.trim() : q.options.filter(o => answer.optionIds.includes(o.id)).map(o => o.label).join(", ")}</dd></div>;
    })}<div><dt>{l("本次授权", "Scope of confirmation")}</dt><dd>{scope}</dd></div></dl>
    <div className="mb-approval-actions"><button type="button" disabled={disabled} onClick={onEdit}>{l("返回编辑", "Edit answer")}</button>
      <button type="button" className="mb-btn-primary" data-testid="confirm-human-decision" disabled={disabled} onClick={onConfirm}>
        {l("确认提交", "Confirm and submit")}</button></div>
  </section>;
}
