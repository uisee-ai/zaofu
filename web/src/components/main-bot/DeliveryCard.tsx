import { useEffect, useRef, useState } from "react";
import { Activity, ArrowUpRight, Clock3, CheckCircle2, CircleAlert, FileCheck2, GitCommitHorizontal, ListPlus, MessageSquarePlus, Play, Users, X } from "lucide-react";
import { mbFetch } from "../../api/mainBotClient";
import { useTeamText } from "./useAgentTeam";
import { useUiPreferences } from "../../app/UiPreferences";
import { deliveryLabel, useDeliveries, type Delivery } from "./useThreadDelivery";
import { relativeTimeShort } from "./types";
import { DeliveryActions, DeliveryHistory, DeliveryTrail, Intervention } from "./DeliveryActions";
import { duration } from "../workflow/workflowIndexModel";
import { WorkflowWaits } from "../workflow/WorkflowWaits";
import "./DeliveryCard.css";

const emptyChange = { goal: "", preserve: "", regression: "" };

type Preview = { local_forms?: boolean; html: string; commit: string; digest: string; entry: string; files: Array<{path: string; sha256: string}> };
type Continuation = { status: string; reviewed_digest: string; commit: string; task_ids: string[] };
type Props = {
  projectId: string; item: Delivery;
  onDraft: (text: string, marker: string) => void;
  onOperations: () => void;
};

function CandidatePreview({ bundle, onClose, onFeedback }: {
  bundle: Preview; onClose: () => void; onFeedback: (size: string) => void;
}) {
  const { t } = useUiPreferences();
  const dialog = useRef<HTMLDialogElement>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  useEffect(() => {
    const modal = dialog.current!;
    modal.showModal();
    return () => modal.close();
  }, []);
  return <dialog className="mb-delivery-preview" ref={dialog} aria-label={t("Verified preview")} onCancel={onClose}>
    <header>
      <strong><CheckCircle2 size={17}/> {t("Verified preview")} <code>{bundle.commit.slice(0, 8)}</code></strong>
      <button type="button" className="mb-btn-ghost" data-testid="mb-preview-feedback" onClick={() => {
        const el = frame.current!;
        onFeedback(el.clientWidth + " × " + el.clientHeight);
      }}><MessageSquarePlus size={15}/>{t("Give feedback")}</button>
      <button type="button" className="mb-icon-btn" aria-label={t("Back to chat")} onClick={onClose}><X size={17}/></button>
    </header>
    <small>{t("Isolated preview. Local progress is not saved.")}</small>
    <iframe ref={frame} srcDoc={bundle.html} title={t("Verified preview")} data-testid="mb-candidate-preview"
      sandbox={bundle.local_forms ? "allow-scripts allow-forms" : "allow-scripts"} referrerPolicy="no-referrer"/>
  </dialog>;
}

function WorkspaceWaits({ waits }: { waits: NonNullable<Delivery["workspace_waits"]> }) {
  const l = useTeamText();
  const stages: Record<string, string> = {
    impl: l("开发", "Implementation"), verify: l("验证", "Verification"), acceptance_review: l("验收", "Acceptance review"),
  };
  return <div className="mb-retry-receipt" data-testid="mb-workspace-wait">
    <Clock3 size={17} aria-hidden/>
    <div>
      {waits.map(wait => {
        const started = Date.parse(wait.created_at);
        return <div key={wait.event_id}>
          <b>{stages[wait.stage] || wait.stage}</b> · {wait.task_id}
          {Number.isFinite(started) && <> · {l("已等待", "Waiting")} <time dateTime={wait.created_at} title={wait.created_at}>
            {duration(Math.max(0, Math.floor((Date.now() - started) / 1000)))}
          </time></>}
        </div>;
      })}
      <small>{l("上一阶段尚未释放工作区，系统会自动重试。如果持续等待，请检查残留的测试进程。",
        "The previous worker has not released the workspace. ZaoFu retries automatically. If the wait persists, check for leftover test processes.")}</small>
    </div>
  </div>;
}

function WorkflowSteps({ item }: { item: Delivery }) {
  const { t } = useUiPreferences();
  const active = item.status === "running" || item.status === "blocked" && !!item.active_roles?.length;
  const steps = item.steps?.filter(step => active
    || !["running", "requested", "reserved"].includes(step.status));
  if (!steps?.length) return null;
  const roles = active ? item.active_roles : undefined;
  return <details className="mb-delivery-steps" data-testid="mb-delivery-steps">
    <summary>
      {t("Workflow steps")}
      {!!roles?.length && <span className="mb-delivery-roles" data-testid="mb-delivery-roles">
        <Users size={13} aria-hidden="true" />{t("Active roles")} · {roles.length}
        <span title={roles.join(", ")}>{roles.slice(0, 3).join(", ")}{roles.length > 3 && "…"}</span>
      </span>}
    </summary>
    {(item.steps_total ?? 0) > steps.length && <small>{t("Showing latest steps")} · {steps.length}</small>}
    <ol>
      {steps.map(step => <li key={step.operation_id} data-status={step.status}>
        <span>{[t(step.stage), step.role, step.task_id].filter(Boolean).join(" · ")}</span>
        <span title={step.reason}>{t(step.status)}{step.attempt_id && <code title={step.attempt_id}> · {step.attempt_id.slice(-8)}</code>}</span>
      </li>)}
    </ol>
  </details>;
}

export function DeliveryCard({ projectId, item, onDraft, onOperations }: Props) {
  const { t } = useUiPreferences();
  const l = useTeamText();
  const { feed, refresh, checkout, error: stale } = useDeliveries()!;
  const [preview, setPreview] = useState<Preview>();
  const [review, setReview] = useState<Continuation>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [changing, setChanging] = useState(false);
  const [edit, setEdit] = useState(emptyChange);
  const [previous, setPrevious] = useState<typeof emptyChange>();
  const pending = useRef<AbortController>();
  const { commit, thread_id, run_id, event_id, preview: source } = item;
  const verified = item.status === "completed" && item.verified && !!commit;
  const playable = verified && source?.status === "available" && !!source.digest;
  const root = feed!.root;
  const worktree = checkout && (checkout.head !== root.head || checkout.branch !== root.branch);
  const different = root.head !== commit || root.dirty !== false || (worktree && checkout.head !== commit);
  const ownerWait = item.activity?.phase === "waiting_human";
  const workspaceWait = item.activity?.phase === "waiting" && !!item.workspace_waits?.length;
  const live = !ownerWait && !workspaceWait &&
    (item.status === "running" || item.activity?.phase === "running" || item.activity?.phase === "recovering");
  const title = t(stale && (live || workspaceWait || ownerWait) ? "Delivery status unavailable" : deliveryLabel(item));
  const stage = item.operation_status === "running" && item.steps?.length
    ? t(item.stage === "fanout_writer_child" ? "Implementing" : item.stage === "fanout_reader_child" ? "Reviewing" : item.stage || "")
    : [item.role, t(item.stage || ""), t(item.operation_status || "")].filter(Boolean).join(" · ");
  const binding = { thread_id, run_id, event_id };
  const fullId = [projectId, thread_id, run_id, event_id, commit, source?.digest].join("/");
  useEffect(() => () => pending.current?.abort(), [fullId]);
  useEffect(() => { if (!playable) setPreview(undefined); }, [playable]);
  useEffect(() => { setReview(undefined); }, [root.head, root.dirty, checkout?.id, stale]);
  async function request<T>(path: string, body: Record<string, unknown>, apply: (response: T) => void) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    const c = new AbortController();
    pending.current = c;
    try {
      const data = await mbFetch<T>(projectId, "/deliveries/" + path, {method:"POST", body, signal:c.signal});
      if (!c.signal.aborted) apply(data);
    } catch (e) {
      if (!c.signal.aborted) {
        setError(String(e));
        setReview(undefined);
        void refresh();
      }
    } finally {
      if (!c.signal.aborted) setBusy(false);
    }
  }

  function open() {
    void request<Preview>("preview", { ...binding, commit, digest: source.digest }, data => {
      if (!data.html || data.commit !== commit || data.digest !== source.digest || data.entry !== source.entry) {
        throw new Error(t("The verified snapshot changed. Refresh and try again."));
      }
      setPreview(data);
    });
  }

  function continueFromCandidate() {
    const input = { ...binding, candidate_event_id:item.candidate_event_id };
    if (!review) {
      void request<Continuation>("continue", input, data => {
        if (data.status !== "preview" || !data.reviewed_digest || data.commit !== commit) {
          throw new Error(t("The candidate is no longer eligible."));
        }
        setReview(data);
      });
    } else {
      void request<{event_id:string; run_id:string}>("continue", {
        ...input, reviewed_digest:review.reviewed_digest, confirmed:true,
      }, data => {
        setReview(undefined);
        if (!data.event_id || !data.run_id) throw new Error(t("Check the request before retrying."));
        setNotice(t("Continuation requested") + " · " + data.run_id);
        void refresh();
      });
    }
  }

  const version = [t("Verified version"), commit, t("Run"), run_id].join(" · ");
  function feedback(size?: string) {
    setPreview(undefined);
    const marker = "[" + t("Feedback") + " · " + version + "]";
    onDraft([marker, size && t("Preview size") + " · " + size,
      different && t("Compare the verified version with the current checkout before editing."), item.task_id && t("Task") + " · " + item.task_id, source?.digest, t("Steps, expected and actual behavior")].filter(Boolean).join("\n"), marker);
  }
  function addChange() {
    const marker = "[" + t("Proposed change") + " · " + version + "]";
    const body = [marker, t("New behavior") + " · " + edit.goal.trim(),
      t("Keep unchanged") + " · " + (edit.preserve.trim() || t("Review existing requirements")),
      t("Regression checks") + " · " + (edit.regression.trim() || t("Recheck previously verified behavior")),
      different && t("Compare the verified version with the current checkout before editing."),
      t("Draft an incremental plan for review. Do not start implementation yet.")];
    onDraft(body.filter(Boolean).join("\n"), body.slice(0,4).join("\n"));
    // The composer now owns the editable text and retains it if sending fails.
    setPrevious(edit);
    setEdit(emptyChange);
    setChanging(false);
  }
  const decision = !stale && item.status === "blocked";
  const accent = stale ? "muted" : verified ? "ok" : decision || ownerWait ? "attention" : live ? "active" : "muted";
  const Icon = verified && !stale ? CheckCircle2 : live && !stale ? Activity : workspaceWait ? Clock3 : CircleAlert;
  const retryPending = live && item.stage === "retry_requested";
  const heading = item.objective || (decision ? l("需要你的决定","Needs your decision") : "");
  const tasks = item.task_counts;
  const claims = item.claim_counts;
  const metrics = verified && tasks && claims && <dl className="mb-delivery-metrics" data-testid="mb-delivery-metrics">
    <div><dt>{l("已结束任务", "Tasks finished")}</dt><dd>{tasks.terminal}/{tasks.total}</dd></div>
    <div><dt>{l("必选目标", "Required goals")}</dt><dd>{claims.closed}/{claims.mandatory}</dd></div>
    <div><dt>{l("未闭合缺口", "Open gaps")}</dt><dd data-warning={claims.open_gaps > 0}>{claims.open_gaps}</dd></div>
  </dl>;
  const versionDetails = <>
    {commit && <div className="mb-delivery-target"><GitCommitHorizontal size={15} aria-hidden/>
      {t(verified ? "Verified version" : "Candidate")} <code title={commit}>{commit.slice(0,8)}</code>
      {different && <span>{t("Project root")} <code title={root.head}>{root.head?.slice(0,8) || t("Unknown")}</code>
        {root.branch && " · " + root.branch}
        {root.dirty && root.has_other_changes !== false && " · " + t("Uncommitted changes")}</span>}
    </div>}
    {commit && !!root.plan_files && <p data-testid="mb-delivery-plans">
      {l("未跟踪的原始计划文件", "Untracked copies of workflow plans")} · {root.plan_files}
    </p>}
    {commit && worktree && <p>{t("Selected worktree")} · {checkout.name} · {checkout.branch} · <code>{checkout.head.slice(0,8)}</code></p>}
  </>;
  const verification = <>
    {item.blockers?.map(b => <p key={b.operation_id} className="mb-delivery-warning">
      {t("Blocked")} · <code>{b.task_id || b.operation_id}</code>{b.reason && ` · ${b.reason}`}
    </p>)}
    {item.reason && (item.status !== "blocked" || stale) &&
      <p className={verified ? "mb-muted" : "mb-delivery-warning"}>{item.reason}</p>}
    {item.verification_summary && <p className="mb-verified-note"><CheckCircle2 size={15}/>{item.verification_summary}</p>}
    {verified && !playable && <p>{source?.reason || t("No verified preview is available.")}</p>}
  </>;
  return <article data-accent={accent} id={"delivery-"+encodeURIComponent(item.id)} className="mb-delivery" data-testid="mb-delivery" data-state={item.status}>
    <header className="mb-outcome">
      <span className="mb-outcome-icon"><Icon size={21} aria-hidden/></span>
      <div>
        <div className="mb-outcome-label">
          <strong>{title}</strong>
          {!stale && ownerWait && <span>{l("尚未交付", "Not delivered")}</span>}
          {!stale && !ownerWait && !workspaceWait && (item.operation_status === "repair_requested" ?
            <span>{item.role} · {item.repair_round}/{item.repair_cap}</span> :
            !decision && item.stage && !["completed", "retry_requested", "accepted"].includes(item.stage) &&
            (live || item.operation_status !== "running") && <span>{stage}</span>)}
          {!heading && !retryPending && (item.task_id || item.request_id) && <span>{item.task_id || item.request_id}</span>}
        </div>
        {heading && <h3>{heading}</h3>}
      </div>
      <time dateTime={item.ts} title={item.ts}>{t(relativeTimeShort(item.ts))}</time>
    </header>
    {!stale && !!item.workspace_waits?.length && <WorkspaceWaits waits={item.workspace_waits}/>}
    <DeliveryTrail item={item}/>

    {item.status === "blocked" && <Intervention key={JSON.stringify([item.operation_id,item.retry?.version,item.progress_event_id])}
      item={item} projectId={projectId} onDraft={onDraft}/>}
    {metrics}
    {(!metrics || !heading) && item.summary && item.summary !== heading && <p className="mb-result-summary">{item.summary}</p>}
    {!verified && !decision && !retryPending && versionDetails}
    {stale && !live && <p role="status">{t("Delivery status unavailable")}</p>}
    {!verified && verification}
    {!!item.unverified?.length && <p className="mb-gap-note"><CircleAlert size={15}/>{t("Not verified")} · {item.unverified.join(" · ")}</p>}
    {item.next_action && <p>{item.next_action}</p>}
    <div className="mb-delivery-actions mb-result-actions">
      {playable && <button type="button" className="mb-btn-primary" data-testid="mb-play-candidate" disabled={busy || stale}
        onClick={open}><Play size={14}/>{t("Try verified version")}</button>}
      {verified && <><button type="button" data-testid="mb-delivery-feedback" className="mb-btn-ghost"
        disabled={stale} onClick={() => feedback()}><MessageSquarePlus size={15}/>{t("Give feedback")}</button>
      <button type="button" data-testid="mb-next-change" disabled={stale}
        className={playable ? "mb-btn-ghost" : "mb-btn-primary"} aria-expanded={changing}
        onClick={() => setChanging(!changing)}><ListPlus size={15}/>{t("Plan next change")}</button></>}
      {item.can_continue && !item.continuation_run_id && !review && !notice &&
        <button type="button" className="mb-btn-primary" disabled={busy || stale} onClick={continueFromCandidate}
          data-testid="mb-check-continuation">{t("Check continuation eligibility")}</button>}
    </div>
    {verified && <DeliveryActions key={fullId} item={item}/>}
    {item.continuation_run_id && <p>{t("Continued in")} · {item.continuation_run_id}</p>}
    {review && item.can_continue && !item.continuation_run_id && <div className="mb-delivery-form">
      <strong>{t("Create a new run with this frozen candidate?")}</strong>
      <span>{review.commit.slice(0,8)} · {review.task_ids.join(", ")}</span>
      <div className="mb-delivery-actions">
        <button type="button" className="mb-btn-primary" disabled={busy || stale} onClick={continueFromCandidate}
          data-testid="mb-confirm-continuation">{t("Confirm continuation")}</button>
        <button type="button" className="mb-btn-ghost" disabled={busy || stale} onClick={() => setReview(undefined)}>{t("Cancel")}</button>
      </div>
    </div>}
    {changing && verified && <div className="mb-delivery-form">
      {previous && <button type="button" className="mb-btn-ghost" data-testid="mb-change-reuse"
        disabled={stale || !!(edit.goal || edit.preserve || edit.regression)} onClick={() => setEdit(previous)}>
        {l("复用上一项变更", "Reuse last change")}
      </button>}
      {different && <p>{t("Compare the verified version with the current checkout before editing.")}</p>}
      {(["goal","preserve","regression"] as const).map(key =>
        <label key={key}>{t({goal:"New behavior",preserve:"Keep unchanged",regression:"Regression checks"}[key])}
          <textarea data-testid={"mb-change-" + key} rows={2} value={edit[key]} maxLength={2000}
            onChange={e => setEdit({...edit, [key]:e.target.value})}/></label>)}
      <button type="button" disabled={stale || !edit.goal.trim()} className="mb-btn-primary" onClick={addChange}
        data-testid="mb-change-apply">{t("Add to draft")}</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!stale && <WorkflowSteps item={item}/>}
    {!stale && <WorkflowWaits projectId={projectId} waits={item.activity?.owner_waits} />}
    <footer className="mb-outcome-footer">
    {!stale && !item.activity?.owner_waits?.length && item.request_id && run_id &&
      <a className="mb-run-link" href={`/?${new URLSearchParams({project: projectId, page: "workflows",
        request: item.request_id, expected_run: run_id})}`}>
        {ownerWait ? l("查看待决工作流", "Review pending workflow") : l("查看工作流", "View workflow")} <ArrowUpRight size={14}/></a>}
    {!verified && <button type="button" className="mb-run-link" onClick={onOperations}>
      {t("View run status")} <ArrowUpRight size={14}/></button>}
    {verified && <details data-testid="mb-delivery-verification">
      <summary><CheckCircle2 size={14}/>{l("验收与版本", "Verification & versions")}</summary>
      {versionDetails}
      {verification}
    </details>}
    {!stale && !!item.plan_reviews?.length && <details data-testid="mb-plan-reviews">
      <summary>{l("计划审批", "Plan reviews")} · {item.plan_reviews.length}</summary>
      {item.plan_reviews.map(review => <p key={review.plan_id}>
        <a className="mb-run-link" href={`/?${new URLSearchParams({
          project: projectId, page: "inbox", plan: review.plan_id,
        })}`}>
          {review.status === "approved" ? l("已批准", "Approved") : review.status === "rejected"
            ? l("已退回", "Returned") : l("待审批", "Pending")} · {review.plan_id} <ArrowUpRight size={14}/>
        </a>
        {review.resolved_event_id && <small> {l("回执", "Receipt")} · {review.resolved_event_id}</small>}
      </p>)}
    </details>}
    <DeliveryHistory item={item}/>
    <details>
      <summary><FileCheck2 size={14}/>{t("Changes and evidence")}{item.files?.length ? " · " + item.files.length : ""}</summary>
      <div>{item.files?.map(file => <code key={file}>{file}</code>)}</div>
      {(decision || retryPending) && versionDetails}
      {retryPending && item.request_id && <p>{l("请求","Request")} · {item.request_id}</p>}
      {item.task_id && <p>{t("Task")} · {item.task_id}</p>}
      <p>{t("Run")} · {run_id}{item.parent_run_id && " ← " + item.parent_run_id}</p>
      <code>{[commit, event_id, item.progress_event_id, item.operation_id, item.attempt_id, source?.digest, ...(item.evidence_refs || [])].filter(Boolean).join("\n")}</code>
    </details>
    </footer>
    {preview && playable && <CandidatePreview bundle={preview} onClose={() => setPreview(undefined)} onFeedback={feedback}/>}
  </article>;
}
