import { useLayoutEffect, useRef } from "react";

// A srcdoc inherits the workbench's strict script policy. A managed preview
// instead receives its content over a one-shot port from an opaque sandbox.
export function HtmlPreviewFrame({ html, title }: { html: string; title: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const managed = !!document.querySelector('meta[name="zf-preview"][content="sandbox-v1"]');

  useLayoutEffect(() => {
    if (!managed) return;
    const ready = (event: MessageEvent) => {
      if (!frame.current || event.source !== frame.current.contentWindow ||
          event.origin !== "null" || event.data !== "zf-preview-ready-v1" ||
          event.ports.length !== 1) return;
      window.removeEventListener("message", ready);
      event.ports[0].postMessage(html);
      event.ports[0].close();
    };
    window.addEventListener("message", ready);
    return () => window.removeEventListener("message", ready);
  }, [managed, html]);

  return <iframe
    ref={frame}
    className="mb-preview-iframe"
    title={title}
    data-testid="mb-html-preview-iframe"
    sandbox="allow-scripts"
    referrerPolicy="no-referrer"
    src={managed ? "/__zf/preview" : undefined}
    srcDoc={managed ? undefined : html}
  />;
}
