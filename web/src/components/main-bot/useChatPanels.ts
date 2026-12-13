import { useEffect, useLayoutEffect, useRef, useState } from "react";

const compactQuery = "(max-width: 920px)";

export function useChatPanels() {
  const shell = useRef<HTMLDivElement>(null);
  const [compact, setCompact] = useState(() => window.matchMedia(compactQuery).matches);
  const [desktopSidebar, setDesktopSidebar] = useState(true);
  const [threadList, setThreadList] = useState(false);
  const [rightOpen, setRightOpen] = useState(false);
  const sidebarOpen = compact ? threadList && !rightOpen : desktopSidebar;
  const activePanel = compact && (rightOpen ? ".mb-right-surface" : sidebarOpen && ".mb-sidebar");

  useEffect(() => {
    const media = window.matchMedia(compactQuery);
    function resize() {
      setCompact(media.matches);
      setThreadList(false);
    }
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);

  useLayoutEffect(() => {
    if (!activePanel) return;
    const opener = document.activeElement;
    const panel = shell.current?.querySelector(activePanel);
    panel?.querySelector<HTMLElement>('button[aria-selected="true"], .mb-new-chat-btn')?.focus();
    function escape(event: KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented || document.querySelector("dialog[open]")) return;
      setThreadList(false);
      setRightOpen(false);
    }
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("keydown", escape);
      if (opener instanceof HTMLElement && opener.isConnected) {
        requestAnimationFrame(() => opener.focus({ preventScroll: true }));
      }
    };
  }, [activePanel]);

  return {
    shell, compact, sidebarOpen, rightOpen, setRightOpen,
    toggleSidebar: () => compact ? setThreadList(open => !open) : setDesktopSidebar(open => !open),
    closeThreadList: () => setThreadList(false),
  };
}
