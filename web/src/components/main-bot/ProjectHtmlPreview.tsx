import { Eye, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { previewMainBotHtml, readMainBotFile } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { HtmlPreviewFrame } from "./HtmlPreviewFrame";
import "./ProjectHtmlPreview.css";

interface Target {
  projectId: string;
  checkoutId?: string;
  path: string;
  blob?: string;
  expected?: string;
}

async function sameBlob(source: string, blob: string) {
  const bytes = new TextEncoder().encode(source);
  const header = new TextEncoder().encode("blob " + bytes.length + "\0");
  const input = new Uint8Array(header.length + bytes.length);
  input.set(header);
  input.set(bytes, header.length);
  const digest = await crypto.subtle.digest(blob.length === 64 ? "SHA-256" : "SHA-1", input);
  return Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("") === blob;
}

function PreviewDialog({ target, onClose }: { target: Target; onClose: () => void }) {
  const { projectId, path, checkoutId, expected, blob } = target;
  const { t } = useUiPreferences();
  const dialog = useRef<HTMLDialogElement>(null);
  const [html, setHtml] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    dialog.current?.showModal();
    let cancelled = false;
    async function load() {
      const file = await readMainBotFile(projectId, path, checkoutId);
      if (cancelled) return;
      if (file.path !== path || file.truncated !== false || !file.content?.trim()
        || (expected !== undefined && expected !== file.content) || (blob && !await sameBlob(file.content, blob))) {
        setError(t("File changed or incomplete. Refresh and review it before previewing."));
        return;
      }
      const result = await previewMainBotHtml(projectId, file.content);
      if (cancelled) return;
      if (!result.html || !result.csp || !result.ok) throw new Error();
      setHtml(result.html);
    }
    void load().catch(() => { if (!cancelled) setError(t("Could not open the sandboxed preview.")); });
    return () => { cancelled = true; };
  }, [projectId, checkoutId, path, expected, blob, t]);
  return (
    <dialog className="mb-project-preview" ref={dialog} onClose={onClose} aria-label={t("Sandboxed preview")}>
      <header>
        <strong>{t("Sandboxed preview")}</strong><bdi className="mono">{path}</bdi>
        <button type="button" className="mb-btn-ghost" onClick={() => dialog.current?.close()}>
          <X size={15} />{t("Close")}
        </button>
      </header>
      {error ? <p role="alert">{error}</p> : html ? <HtmlPreviewFrame title={path} html={html} />
        : <p role="status">{t("Preparing preview…")}</p>}
    </dialog>
  );
}

export function ProjectHtmlPreview(target: Target) {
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
