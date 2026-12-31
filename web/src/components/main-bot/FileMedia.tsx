import { useCallback, useEffect, useRef, useState } from "react";
import { ZoomIn, ZoomOut } from "lucide-react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { useUiPreferences } from "../../app/UiPreferences";

export function mediaBytes(value: string) {
  const binary = atob(value.slice(value.indexOf(",") + 1));
  return Uint8Array.from(binary, c => c.charCodeAt(0));
}

// Render one page at a time. Never embed an active PDF document or follow its links.
function PdfPage({ pdf, number, onError }: { pdf: PDFDocumentProxy; number: number; onError: () => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    let active = true;
    let cancel: (() => void) | undefined;
    void pdf.getPage(number).then(async page => {
      if (!active || !canvas.current) return;
      const initial = page.getViewport({ scale: 1 });
      const scale = Math.min(2, 2400 / Math.max(initial.width, initial.height));
      const viewport = page.getViewport({ scale });
      canvas.current.width = viewport.width;
      canvas.current.height = viewport.height;
      const task = page.render({ canvas: canvas.current, viewport, annotationMode: 0 });
      cancel = () => task.cancel();
      await task.promise;
      page.cleanup();
    }).catch(() => { if (active) onError(); });
    return () => { active = false; cancel?.(); };
  }, [pdf, number, onError]);
  return <canvas ref={canvas} aria-label={"PDF · " + number} />;
}

export function FileMedia({ path, value }: { path: string; value: string }) {
  const { t } = useUiPreferences();
  const document = value.startsWith("data:application/pdf;");
  const [pdf, setPdf] = useState<PDFDocumentProxy>();
  const [failed, setFailed] = useState(false);
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(100);
  const fail = useCallback(() => setFailed(true), []);
  useEffect(() => {
    if (!document) return;
    let active = true;
    let dispose: (() => void) | undefined;
    void Promise.all([import("pdfjs-dist/build/pdf.min.mjs"), import("pdfjs-dist/build/pdf.worker.min.mjs?url")])
      .then(async ([lib, worker]) => {
        if (!active) return;
        lib.GlobalWorkerOptions.workerSrc = worker.default;
        const task = lib.getDocument({ data: mediaBytes(value), useWorkerFetch: false,
          useWasm: false, maxImageSize: 16_000_000 });
        dispose = () => { void task.destroy(); };
        const result = await task.promise;
        if (active) setPdf(result);
      }).catch(() => { if (active) fail(); });
    return () => { active = false; dispose?.(); };
  }, [document, value, fail]);

  if (failed) return <p role="alert">{t("Could not display this file. Download it to open locally.")}</p>;
  if (document && !pdf) return <p role="status">{t("Preparing preview…")}</p>;
  return <div className="mb-file-media">
    <div className="mb-media-tools">
      {pdf && <>
        <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={page === 1}
          onClick={() => setPage(page - 1)}>{t("Previous page")}</button>
        <span>{page} / {pdf.numPages}</span>
        <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={page === pdf.numPages}
          onClick={() => setPage(page + 1)}>{t("Next page")}</button>
      </>}
      <button type="button" className="mb-icon-btn" disabled={zoom <= 50} aria-label={t("Zoom out")}
        onClick={() => setZoom(zoom - 25)}><ZoomOut size={15}/></button>
      <button type="button" className="mb-btn-ghost mb-btn-sm" onClick={() => setZoom(100)}>{zoom}%</button>
      <button type="button" className="mb-icon-btn" disabled={zoom >= 300} aria-label={t("Zoom in")}
        onClick={() => setZoom(zoom + 25)}><ZoomIn size={15}/></button>
    </div>
    <div className="mb-media-scroll">
      <div style={{width: zoom + "%"}}>
        {pdf ? <PdfPage key={page} pdf={pdf} number={page} onError={fail}/>
          : <img src={value} alt={path} onError={fail}/>}
      </div>
    </div>
  </div>;
}
