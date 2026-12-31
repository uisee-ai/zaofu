import { useEffect, useRef, useState } from "react";
import { Check, Copy, Monitor, ShieldCheck, Smartphone, type LucideIcon } from "lucide-react";
import { usePreviewText } from "./htmlArtifacts";

export function PreviewAction({ label, icon: Icon, pressed, onClick }: {
  label: string; icon: LucideIcon; pressed?: boolean; onClick: () => void;
}) {
  return <button type="button" className="mb-icon-btn mb-preview-action" aria-label={label}
    title={label} aria-pressed={pressed} onClick={onClick}><Icon size={15}/></button>;
}

export function DeviceButtons({ phone, change }: { phone: boolean; change: (mobile: boolean) => void }) {
  const tr = usePreviewText();
  return <div className="mb-preview-devices">
    <PreviewAction label={tr("自适应宽度", "Fit width")} icon={Monitor} pressed={!phone} onClick={() => change(false)}/>
    <PreviewAction label={tr("手机宽度 · 390 px", "Phone width · 390 px")} icon={Smartphone}
      pressed={phone} onClick={() => change(true)}/>
  </div>;
}

export function PreviewSafety() {
  const tr = usePreviewText();
  const ref = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    function outside(e: Event) {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    }
    function escape(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false);
        ref.current?.querySelector("button")?.focus();
        e.stopPropagation();
      }
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    document.addEventListener("keydown", escape, true);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      document.removeEventListener("keydown", escape, true);
    };
  }, [open]);
  const label = tr("预览安全说明", "Preview security");
  return <div className="mb-preview-safety" ref={ref}>
    <button type="button" className="mb-icon-btn" aria-label={label} aria-expanded={open}
      title={label} onClick={() => setOpen(!open)}><ShieldCheck size={15}/></button>
    {open && <div role="note"><strong>{tr("隔离预览", "Isolated preview")}</strong>
      <p>{tr("内容经服务端校验后在独立沙箱中运行。允许内联脚本，限制外部资源。下载的原文件不带预览保护。",
        "Server-checked content runs in a sandbox. Inline scripts can run. External resources are restricted. Downloaded originals run outside these protections.")}</p>
      <code>sandbox=allow-scripts · no-referrer</code>
    </div>}
  </div>;
}

export function CopySource({ source }: { source: string }) {
  const tr = usePreviewText();
  const [status, set] = useState("");
  useEffect(() => {
    if (!status) return;
    const timer = window.setTimeout(() => set(""), 2800);
    return () => window.clearTimeout(timer);
  }, [status]);
  async function copy() {
    try {
      if (navigator.clipboard) await navigator.clipboard.writeText(source);
      else {
        const input = document.createElement("textarea");
        input.value = source;
        document.body.append(input);
        try {
          input.select();
          if (!document.execCommand("copy")) throw new Error();
        } finally { input.remove(); }
      }
      set("ok");
    } catch { set("failed"); }
  }
  return <div className="mb-preview-copy">
    <PreviewAction label={tr("复制源码", "Copy source")} icon={status === "ok" ? Check : Copy} onClick={copy}/>
    {status && <span role="status">{status === "ok" ? tr("已复制", "Copied") :
      tr("复制失败，请下载源码", "Copy failed. Download the source instead.")}</span>}
  </div>;
}
