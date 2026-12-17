import { useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";

// The composer can sit inside a scrolling conversation or a centered start page.
export function CheckoutPopover({ anchor, label, menu, className, children, dismiss }: {
  anchor: RefObject<HTMLButtonElement>;
  label: string;
  menu?: boolean;
  className: string;
  children: ReactNode;
  dismiss: (restoreFocus: boolean) => void;
}) {
  const panel = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const node = panel.current!;
    function place() {
      const rect = anchor.current?.getBoundingClientRect();
      if (!rect) return;
      const above = rect.top - 14;
      const below = window.innerHeight - rect.bottom - 14;
      const upward = below < Math.min(320, node.scrollHeight + 2) && above > below;
      const left = rect.left + node.offsetWidth > window.innerWidth - 8 ? rect.right - node.offsetWidth : rect.left;
      node.style.left = Math.max(8, Math.min(left, window.innerWidth - node.offsetWidth - 8)) + "px";
      node.style.top = upward ? "auto" : rect.bottom + 6 + "px";
      node.style.bottom = upward ? window.innerHeight - rect.top + 6 + "px" : "auto";
      node.style.maxHeight = Math.max(80, Math.min(510, upward ? above : below)) + "px";
    }
    place();
    (node.querySelector<HTMLElement>("[data-initial-focus], [role=menuitem]") || node).focus({ preventScroll: true });
    const observer = new ResizeObserver(place);
    observer.observe(node);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [anchor]);

  useLayoutEffect(() => {
    function outside(event: Event) {
      const target = event.target as Node;
      if (!panel.current?.contains(target) && !anchor.current?.contains(target)) dismiss(false);
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [anchor, dismiss]);

  return createPortal(
    <div ref={panel} role={menu ? "menu" : "dialog"} aria-label={label} tabIndex={-1}
      className={`mb-checkout-popover ${className}`} onKeyDown={event => {
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          dismiss(true);
        } else if (menu) {
          const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>("[role=menuitem]"));
          const i = buttons.indexOf(event.target as HTMLButtonElement);
          const next = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: buttons.length - 1 }[event.key];
          if (next !== undefined) {
            event.preventDefault();
            buttons[(next + buttons.length) % buttons.length].focus();
          }
        }
      }}>{children}</div>, document.body,
  );
}
