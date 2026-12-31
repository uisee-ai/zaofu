import { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import "./schedules.css";

export function Drawer({ name, close, children }: { name: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current!;
    d.showModal();
    return () => d.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className="sc sc-drawer"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      aria-label={name}
    >
      <header>
        <h2>{name}</h2>
        <button aria-label="Close" onClick={close}>
          <X size={18} />
        </button>
      </header>
      {children}
    </dialog>
  );
}
