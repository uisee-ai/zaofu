import { useLayoutEffect, useRef } from "react";

// A srcdoc inherits the workbench's strict script policy. A managed preview
// instead receives its content over a one-shot port from an opaque sandbox.
export function HtmlPreviewFrame({ html, title }: { html: string; title: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const managed = !!document.querySelector('meta[name="zf-preview"][content="sandbox-v1"]');

  useLayoutEffect(() => {
    const element = frame.current;
    if (!element) return;
    // Canvas apps read viewport dimensions during parsing. Wait for the iframe to have a layout.
    let raf = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        if (!element.clientWidth || !element.clientHeight) return;
        observer.disconnect();
        if (managed) element.src = "/__zf/preview";
        else element.srcdoc = html;
      });
    });
    const ready = (event: MessageEvent) => {
      if (!frame.current || event.source !== frame.current.contentWindow ||
          event.origin !== "null" || event.data !== "zf-preview-ready-v1" ||
          event.ports.length !== 1) return;
      window.removeEventListener("message", ready);
      event.ports[0].postMessage(html);
      event.ports[0].close();
    };
    if (managed) window.addEventListener("message", ready);
    observer.observe(element);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(raf);
      window.removeEventListener("message", ready);
    };
  }, [managed, html]);

  return <iframe
    ref={frame}
    className="mb-preview-iframe"
    title={title}
    data-testid="mb-html-preview-iframe"
    sandbox="allow-scripts"
    referrerPolicy="no-referrer"
  />;
}
