import { Eye, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ReviewView } from "./reviewModel";
import { mbFetch, previewMainBotHtml, readMainBotFile } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { HtmlPreviewFrame } from "./HtmlPreviewFrame";
import "./ProjectHtmlPreview.css";

export interface PreviewTarget {
  projectId: string;
  checkoutId?: string;
  path: string;
  blob?: string;
  expected?: string;
  checkpoint?: { thread: string; id: string; open: () => void };
}

async function sameBlob(source: string, blob: string, versions?: string[]) {
  if (versions) return versions.includes(blob);
  if (!crypto.subtle) return false;
  const bytes = new TextEncoder().encode(source);
  const header = new TextEncoder().encode("blob " + bytes.length + "\0");
  const input = new Uint8Array(header.length + bytes.length);
  input.set(header);
  input.set(bytes, header.length);
  const digest = await crypto.subtle.digest(blob.length === 64 ? "SHA-256" : "SHA-1", input);
  return Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("") === blob;
}

export function PreviewDialog({ target, onClose }: { target: PreviewTarget; onClose: () => void }) {
  const { projectId, path, checkoutId, expected, blob, checkpoint } = target;
  const page = /\.html?$/i.test(path);
  const [source, setSource] = useState("");
  const [showCode, setShowCode] = useState(!page);
  const { t } = useUiPreferences();
  const dialog = useRef<HTMLDialogElement>(null);
  const [html, setHtml] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    dialog.current?.showModal();
    let cancelled = false;
    async function load() {
      let version = blob;
      if (checkpoint && page) {
        const query = new URLSearchParams({ checkout_id: checkoutId || "", checkpoint_id: checkpoint.id });
        const view = await mbFetch<ReviewView>(projectId,
          `/threads/${encodeURIComponent(checkpoint.thread)}/review?${query}`);
        if (cancelled) return;
        version = view.files.find(f => f.path === path)?.preview_blob;
        if (view.checkout_id !== checkoutId || view.checkpoint_id !== checkpoint.id || view.stale || !version) {
          setError(t("File changed or incomplete. Refresh and review it before previewing."));
          return;
        }
      }
      const file = await readMainBotFile(projectId, path, checkoutId);
      if (cancelled) return;
      if (file.path !== path || file.truncated !== false || !file.content?.trim()
        || (expected !== undefined && expected !== file.content) || (version && !await sameBlob(file.content, version, file.preview_blobs))) {
        setError(t("File changed or incomplete. Refresh and review it before previewing."));
        return;
      }
      if (cancelled) return;
      setSource(file.content);
      if (!page) return;
      const result = await previewMainBotHtml(projectId, file.content, "fixed");
      if (cancelled) return;
      if (!result.html || !result.csp || !result.ok) throw new Error();
      setHtml(result.html);
    }
    void load().catch(err => {
      if (cancelled) return;
      if (err?.status === 404) setError(t("File unavailable in this workspace."));
      else if (err?.status === 403 || err?.status === 401) setError(t("Preview requires workspace access."));
      else if (err?.status === 400) setError(t("Preview rejected by policy. Check the file size and viewport units."));
      else setError(t("Could not open the sandboxed preview."));
    });
    return () => { cancelled = true; };
  }, [projectId, checkoutId, path, expected, blob, checkpoint, page, t]);
  return (
    <dialog className="mb-project-preview" ref={dialog} onClose={onClose} aria-label={t("Sandboxed preview")}>
      <header>
        <strong>{showCode ? t("Source") : t("Sandboxed preview")}</strong>
        <bdi title={path} className="mono">{path}</bdi>
        {source && page && <button type="button" className="mb-btn-ghost" onClick={() => setShowCode(v => !v)}>
          {showCode ? t("Preview") : t("Source")}
        </button>}
        {checkpoint && <button type="button" className="mb-btn-ghost" onClick={() => {
          dialog.current?.close();
          checkpoint.open();
        }}>{t("View changes")}</button>}
        {source && <button type="button" className="mb-btn-ghost" onClick={() => {
          const url = URL.createObjectURL(new Blob([source], { type: "application/octet-stream" }));
          const a = document.createElement("a");
          a.href = url;
          a.download = path.split("/").pop() || "download";
          a.click();
          window.setTimeout(() => URL.revokeObjectURL(url), 1000);
        }}>{t("Download file")}</button>}
        <button type="button" className="mb-btn-ghost" onClick={() => dialog.current?.close()}>
          <X size={15} />{t("Close")}
        </button>
      </header>
      {html && <div className="mb-preview-view" hidden={showCode}><HtmlPreviewFrame title={path} html={html} /></div>}
      {showCode && source ? <pre>{source}</pre> : error ? <p role="alert">{error}</p>
        : !html && <p role="status">{t("Preparing preview…")}</p>}
    </dialog>
  );
}

export function ProjectHtmlPreview(target: PreviewTarget) {
  const { t } = useUiPreferences();
  const [open, setOpen] = useState(false);
  if (!/\.html?$/i.test(target.path)) return null;
  return <>
    <button type="button" className="mb-btn-ghost mb-btn-sm" data-testid="mb-project-preview"
      title={t("Run this page in an isolated preview")} aria-haspopup="dialog"
      onClick={() => setOpen(true)}><Eye size={14} />{t("Preview")}</button>
    {open && <PreviewDialog target={target} onClose={() => setOpen(false)} />}
  </>;
}
