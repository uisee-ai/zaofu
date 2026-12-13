import { useEffect, useRef, useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { AnalysisNotice, analysisSettings, canAnalyze, type AnalysisModel } from "./AnalysisModel";
import { IndependentTests } from "./MainBotReviewPane";
import { analysisObjective, matchingRegression, reproductionDraft, type BugInput, type BugAnalysis } from "./bugReproduction";
import { useReviewDiff } from "./useReviewDiff";
import "./BugRegression.css";

type Props = AnalysisModel & {
  projectId: string; threadId: string; checkoutId?: string;
  screenshot?: string; screenshotDataUrl?: string; pageAnnotation?: string;
  onDraft: (text: string) => void;
};

export function BugRegression(props: Props) {
  return <BugForm key={JSON.stringify([props.projectId, props.threadId, props.checkoutId])} {...props} />;
}

function BugForm({ projectId, threadId, checkoutId, screenshot, screenshotDataUrl, pageAnnotation, onDraft, ...selection }: Props) {
  const { t } = useUiPreferences();
  const review = useReviewDiff(projectId, threadId, checkoutId);
  const [source, setSource] = useState<"description" | "log">("description");
  const [evidence, setEvidence] = useState("");
  const [expected, setExpected] = useState("");
  const [steps, setSteps] = useState("");
  const [image, selectImage] = useState<string>();
  const [annotation, selectAnnotation] = useState<string>();
  if (!checkoutId) return <p>{t("Select a Git workspace first.")}</p>;
  const view = review.diff;
  const selectedImage = image && image === screenshotDataUrl ? image : undefined;
  const input = {
    source, evidence, expected, steps, checkoutId,
    screenshot: selectedImage ? screenshot : undefined,
    pageAnnotation: annotation === pageAnnotation ? annotation : undefined,
    head: view?.head || "", tree: view?.workspace_tree || "",
  };
  const pairs = view ? matchingRegression(view.checks, view.workspace_tree, view.head) : [];
  return <section className="mb-bug" data-testid="mb-bug-regression">
    <header><strong>{t("Reproduce a bug")}</strong>
      <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={review.loading} onClick={() => void review.loadDiff()}>
        {t("Refresh")}
      </button>
    </header>
    {review.error && <p role="alert">{review.error}</p>}
    <label>{t("Evidence source")}
      <select className="mb-inline-input" value={source} onChange={(e) => setSource(e.target.value === "log" ? "log" : "description")}>
        <option value="description">{t("User description")}</option>
        <option value="log">{t("Error log")}</option>
      </select>
    </label>
    <textarea className="mb-inline-input" rows={4} maxLength={6000} aria-label={t("Bug evidence")}
      placeholder={t("Paste an error or describe what happened")} value={evidence} onChange={(e) => setEvidence(e.target.value)} />
    {screenshot && screenshotDataUrl && <label className="mb-bug-material">
      <input type="checkbox" checked={!!selectedImage} onChange={(e) => selectImage(e.target.checked ? screenshotDataUrl : undefined)}/>
      {t("Include screenshot")} · {screenshot}
    </label>}
    {pageAnnotation && <label className="mb-bug-material">
      <input type="checkbox" checked={pageAnnotation === annotation}
        onChange={(e) => selectAnnotation(e.target.checked ? pageAnnotation : undefined)}/>
      {t("Include page annotation")}
    </label>}
    {!screenshot && !pageAnnotation && <small>{t("You can also attach a screenshot or page annotation in the composer.")}</small>}
    <label>{t("Inputs and steps, one per line")}
      <textarea className="mb-inline-input" rows={3} maxLength={2000} value={steps} onChange={(e) => setSteps(e.target.value)} />
    </label>
    <label>{t("Expected result")}
      <input className="mb-inline-input" maxLength={500} value={expected} onChange={(e) => setExpected(e.target.value)} />
    </label>
    <BugDraft input={input} selection={selection} image={selectedImage} onDraft={onDraft} review={review}/>
    {view && <>
      <strong>{t("Regression comparison")}</strong>
      {pairs.length ? pairs.map(({ before, after }) =>
        <div className="mb-goal-banner" key={after.id} data-testid="mb-bug-pair">
          <code>{after.path}</code>
          <span>{t("Failed")} {before.tree.slice(0, 8)} → {t("passed")} {after.tree.slice(0, 8)}</span>
        </div>) : <small>{t("Run the same test before and after the fix. Only matching checks on the current version are compared.")}</small>}
      <IndependentTests review={review} view={view} />
      {view.check_id && <details open>
        <summary>{t("View repair diff")} · {view.base_tree.slice(0, 8)} → {view.target_tree.slice(0, 8)}</summary>
        <pre>{view.rows.map((row) => row.text).join("\n")}</pre>
      </details>}
    </>}
  </section>;
}

function BugDraft({ input, selection, image, onDraft, review }: {
  input: BugInput; selection: AnalysisModel; image?: string; onDraft: Props["onDraft"]; review: ReturnType<typeof useReviewDiff>;
}) {
  const { t } = useUiPreferences();
  const [report, setReport] = useState<BugAnalysis>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController>();
  const objective = analysisObjective(input);
  const draft = reproductionDraft(input, report);
  const tooLong = objective.length > 4000;
  const imageBytes = image ? (image.length - image.indexOf(",") - 1) * 3 / 4
    - (image.endsWith("==") ? 2 : image.endsWith("=") ? 1 : 0) : 0;
  const badImage = image && (!/^data:image\/(png|jpeg|webp);base64,/.test(image) || imageBytes > 5 * 1024 * 1024);
  useEffect(() => {
    setReport(undefined);
    setError("");
    setBusy(false);
    return () => request.current?.abort();
  }, [objective, image, selection.backend, selection.model, selection.effort, input.head, input.tree]);

  async function analyze(verify?: BugAnalysis) {
    if (busy || !draft || !canAnalyze(selection)) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError("");
    try {
      const result = await mbFetch<BugAnalysis>(review.projectId,
        `/threads/${encodeURIComponent(review.threadId)}/operations/analyze`, {
          method: "POST", signal: controller.signal,
          body: { kind: "bug", ...analysisSettings(selection), checkout_id: input.checkoutId, confirmed: true,
            objective, image_data_url: image, verify_version: verify?.version, verify_ref: verify?.artifact_ref.ref },
        });
      if (controller.signal.aborted) return;
      if (result.kind !== "bug" || !result.version || (verify ? result.version !== verify.version
        : !result.advice || !reproductionDraft(input, result))) {
        throw new Error(t("The worktree or evidence changed. Refresh and generate the steps again."));
      }
      if (verify) onDraft(draft);
      else setReport(result);
    } catch (err) {
      if (controller.signal.aborted) return;
      setReport(undefined);
      setError(err instanceof Error ? err.message : t("Action failed"));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return <>
    <AnalysisNotice selection={selection} error={error} />
    <small>{t("Check for private information before sending. Adding a draft does not run code.")}</small>
    {tooLong && <small>{t("Shorten the selected evidence to 4,000 characters for analysis.")}</small>}
    {badImage && <small>{t("Choose a PNG, JPEG or WebP image up to 5 MiB.")}</small>}
    <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={!draft || busy || review.loading || tooLong || !!badImage || !canAnalyze(selection)}
      onClick={() => void analyze()}>{t(busy ? "Working…" : "Generate reproduction steps")}</button>
    {draft && <details open={!!report}><summary>{t("Review reproduction steps")}</summary><pre>{draft}</pre></details>}
    <button type="button" className="mb-btn-primary mb-btn-sm" disabled={!draft || busy || review.loading}
      onClick={() => report ? void analyze(report) : onDraft(draft)}>{t("Add reproduction steps to draft")}</button>
  </>;
}
