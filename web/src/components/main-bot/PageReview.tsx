import { useEffect, useRef, useState } from "react";
import { ArrowRight, ExternalLink, Image, RefreshCw, X } from "lucide-react";
import { mbFetch } from "../../api/mainBotClient";
import type { ServiceBinding } from "../../api/mainBotServiceClient";
import { useUiPreferences } from "../../app/UiPreferences";
import type { ComposerChip } from "./types";
import "./PageReview.css";

type ElementNote = {
  target_id: string; target: string; text: string; fingerprint: string;
  x: number; y: number; width: number; height: number;
};
type Snapshot = {
  entries: ElementNote[]; url: string; image?: string; width: number; height: number;
  blocked?: number; tree: string; head: string;
};
type Prepared = { key: string; message: string; image: string };
type Result = {
  tree: string; receipt: string; before: string; actual: string; expected: string; blocked: number;
  before_image?: string; image?: string;
  diff: {diff: string; target_tree: string; base_tree: string; truncated: boolean};
  checks: Array<{id: string; command: string; status: string; stale: boolean}>;
};
type Props = {
  projectId: string; threadId: string; service: ServiceBinding; branch: string;
  onAttach: (chip: ComposerChip) => void; onClose: () => void; onReview: () => void;
};

function PageMap({page, selected, choose}: {
  page: Snapshot; selected?: ElementNote; choose: (item: ElementNote) => void;
}) {
  const { t } = useUiPreferences();
  if (!page.entries.length) return <p>{t("No selectable text. Try the rendered view or open the service.")}</p>;
  if (!page.image) return <div className="mb-page-text">
    {page.entries.map((item, n) => <button key={n} aria-pressed={item === selected} onClick={() => choose(item)}>
      {item.text}
    </button>)}
  </div>;
  return <div className="mb-page-image">
    <img src={`data:image/png;base64,${page.image}`} alt={t("Redacted page layout")} />
    {page.entries.map((item, n) => <button
      key={n} aria-label={item.text} aria-pressed={item === selected} onClick={() => choose(item)}
      style={{left: item.x / page.width * 100 + "%", top: item.y / page.height * 100 + "%",
        width: item.width / page.width * 100 + "%", height: item.height / page.height * 100 + "%"}}
    />)}
  </div>;
}

export function PageReview({projectId, threadId, service, branch, onClose, onAttach, onReview}: Props) {
  const { t } = useUiPreferences();
  const modal = useRef<HTMLDialogElement>(null);
  const request = useRef<AbortController | null>(null);
  const storage = JSON.stringify(["zf.page-review", projectId, threadId, service.checkout_id, service.service_id]);
  const [last, setLast] = useState(() => {
    try { return localStorage.getItem(storage) || ""; } catch { return ""; }
  });
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [selected, select] = useState<ElementNote>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [expected, setExpected] = useState("");
  const [steps, setSteps] = useState("");
  const [includeUrl, setIncludeUrl] = useState(true);
  const [includeTarget, setIncludeTarget] = useState(true);
  const [includeImage, setIncludeImage] = useState(false);
  const [result, setResult] = useState<Result>();

  async function run<T>(body: Record<string, unknown>, done: (data: T) => void) {
    const controller = new AbortController();
    request.current?.abort();
    request.current = controller;
    setBusy(true);
    setError("");
    try {
      const data = await mbFetch<T>(projectId, `/threads/${encodeURIComponent(threadId)}/page-review`, {
        method: "POST", signal: controller.signal,
        body: {...body, checkout_id: service.checkout_id, service_id: service.service_id},
      });
      if (!controller.signal.aborted) done(data);
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : t("Page unavailable"));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function capture(visual: boolean) {
    select(undefined);
    setSnapshot(undefined);
    setIncludeImage(false);
    setResult(undefined);
    void run<Snapshot>({action: "capture", visual}, setSnapshot);
  }

  useEffect(() => {
    const el = modal.current!;
    el.showModal();
    capture(false);
    return () => { request.current?.abort(); el.close(); };
  }, []); // Keyed by the calling project, thread and service instance.

  function attach() {
    if (!selected || !snapshot || !expected.trim()) return;
    void run<Prepared>({
      action: "prepare", visual: Boolean(snapshot.image), tree: snapshot.tree, head: snapshot.head,
      target_id: selected.target_id, target: selected.target, fingerprint: selected.fingerprint,
      expected, steps, include_url: includeUrl, include_target: includeTarget, include_image: includeTarget && includeImage,
    }, ({key, message, image}) => {
      try { localStorage.setItem(storage, key); } catch { /* The evidence remains available on the server. */ }
      setLast(key);
      onAttach({
        id: "page-" + key, kind: "quote", label: t("Page annotation"), detail: message, value: message,
        pageAnnotation: {key, service_id: service.service_id, projectId, threadId, checkoutId: service.checkout_id},
        dataUrl: image ? "data:image/png;base64," + image : undefined,
      });
      onClose();
    });
  }

  return <dialog className="mb-page-review" aria-label={t("Annotate page")} ref={modal} onCancel={onClose}>
    <header>
      <strong>{t("Annotate page")}</strong>
      <span>{branch} · {service.url}</span>
      <a href={service.url} target="_blank" rel="noreferrer noopener">{t("Open service")} <ExternalLink size={13}/></a>
      <button aria-label={t("Close")} onClick={onClose}><X size={16}/></button>
    </header>
    <div className="mb-page-tools">
      <button disabled={busy} onClick={() => capture(false)}><RefreshCw size={14}/>{t("Read page text")}</button>
      <button disabled={busy} onClick={() => capture(true)}><Image size={14}/>{t("Render in Docker")}</button>
      {last && <button disabled={busy} onClick={() => {
        setResult(undefined);
        select(undefined);
        setSnapshot(undefined);
        setIncludeImage(false);
        void run<Result>({action: "recheck", key: last}, setResult);
      }}>{t("Recheck last annotation")}</button>}
      {busy && <span role="status">{t("Reading page…")}</span>}
    </div>
    {error && <p role="alert">{error}</p>}
    <div className="mb-page-grid">
      <section>
        {result ? <>
          <h3>{t("Changes since annotation")}</h3>
          {result.before_image && result.image && <div className="mb-page-comparison">
            <img alt={result.before} src={"data:image/png;base64," + result.before_image} />
            <ArrowRight size={16}/>
            <img alt={result.actual} src={"data:image/png;base64," + result.image} />
          </div>}
          <code>{result.diff.base_tree.slice(0, 9)} → {result.tree.slice(0, 9)}</code>
          <pre>{result.diff.diff ? result.diff.diff.split("\n").map((line, i) =>
            <span key={i} className={line.startsWith("+") ? "mb-stat-add" : line.startsWith("-") ? "mb-stat-del" : ""}>
              {line + "\n"}
            </span>) : t("No source changes")}</pre>
          {result.diff.truncated && <p>{t("Diff truncated")}</p>}
        </> : snapshot && <>
          <p>{t("Select text to report a problem. The preview conceals form fields and media.")}</p>
          <PageMap page={snapshot} selected={selected} choose={select}/>
        </>}
      </section>
      <aside>
        <small>{t("Read-only replay of the service home page. No clicks, sign-in or payments.")}</small>
        {!!(result?.blocked ?? snapshot?.blocked) && <small>{t("Some page requests were blocked. Check the original service.")}</small>}
        {result ? <>
          <h3>{t("Observed result")}</h3>
          <div className="mb-page-observation">{result.before} <ArrowRight size={16}/> <b>{result.actual}</b></div>
          <p>{t("Expected behavior")} · {result.expected}</p>
          <h3>{t("Independent tests")}</h3>
          {!result.checks.some(c => !c.stale) && <p>{t("No test for this version")}</p>}
          {result.checks.slice(0, 5).map(c => <p key={c.id} className={c.stale ? "mb-muted" : ""}>
            <code>{c.command}</code> · <strong className={!c.stale && c.status === "passed" ? "mb-stat-add" : ""}>
              {t(c.status)} {c.stale && t("Out of date")}
            </strong>
          </p>)}
          <button onClick={onReview}>{t("Review diff and run tests")}</button>
          <small>{t("Evidence")} · {result.receipt}</small>
        </> : <>
          {snapshot && <code>{t("Source version")} · {snapshot.tree.slice(0, 12)}</code>}
          <div className="mb-page-observation">{selected?.text ?? t("Select a page element")}</div>
          <label>{t("Expected behavior")}
            <textarea maxLength={500} value={expected} onChange={e => setExpected(e.target.value)} rows={3}/>
          </label>
          <label>{t("Reproduction notes")}
            <textarea maxLength={500} value={steps} onChange={e => setSteps(e.target.value)} rows={2}/>
          </label>
          <label><input type="checkbox" checked={includeUrl} onChange={e => setIncludeUrl(e.target.checked)}/> {t("Include page URL")}</label>
          <label><input type="checkbox" checked={includeTarget} onChange={e => setIncludeTarget(e.target.checked)}/> {t("Include element location")}</label>
          {selected && includeTarget && <small>{selected.target}</small>}
          {snapshot?.image && selected && includeTarget &&
            <label><input type="checkbox" checked={includeImage} onChange={e => setIncludeImage(e.target.checked)}/> {t("Include redacted selection image")}</label>}
          <small>{t("Attaching saves this evidence. Review the draft before sending.")}</small>
          <button className="mb-page-add" disabled={!selected || !expected.trim() || busy} onClick={attach}>{t("Attach to chat")}</button>
        </>}
      </aside>
    </div>
  </dialog>;
}
