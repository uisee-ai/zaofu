import type { MainBotSurfaceTab, MainBotWorkflowPreviewTarget } from "./types";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

const compactQuery = "(max-width: 920px)";
const pinKey = "zf.chat.sidebar-pinned.v1";

function readPinned() {
  try { return localStorage.getItem(pinKey) === "1"; }
  catch { return false; }
}

export function useChatPanels() {
  const shell = useRef<HTMLDivElement>(null);
  const [compact, setCompact] = useState(() => window.matchMedia(compactQuery).matches);
  const [sidebarPinned, setSidebarPinned] = useState(readPinned);
  const [threadList, setThreadList] = useState(false);
  const [rightOpen, setRightOpen] = useState(false);
  const [roomForBoth, setRoomForBoth] = useState(false);
  const canPin = !compact && (!rightOpen || roomForBoth);
  const docked = canPin && sidebarPinned;
  const sidebarOpen = compact && rightOpen ? false : docked || threadList;
  const sidebarClass = !sidebarOpen ? "" : (compact || docked ? "has-sidebar" : "peek-sidebar");
  const activePanel = compact && rightOpen ? ".mb-right-surface" : !docked && threadList && ".mb-sidebar";

  useLayoutEffect(() => {
    const root = shell.current;
    if (!root) return;
    // Measure the workspace after project navigation. Keep space for the composer beside both panels.
    const measure = () => setRoomForBoth(root.clientWidth >= 992);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    return () => observer.disconnect();
  }, []);

  function setPinned(pinned: boolean) {
    setSidebarPinned(pinned);
    try { localStorage.setItem(pinKey, pinned ? "1" : "0"); }
    catch { /* Keep the current tab usable without persistent storage. */ }
  }

  function toggleSidebar() {
    if (docked) setPinned(false);
    setThreadList(!sidebarOpen);
  }

  function togglePin() {
    setThreadList(sidebarPinned);
    setPinned(!sidebarPinned);
  }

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
    const toggle = shell.current?.querySelector<HTMLElement>(".mb-thread-toggle");
    const opener = activePanel === ".mb-sidebar" ? toggle : document.activeElement;
    const panel = shell.current?.querySelector(activePanel);
    const focusTarget = compact ? 'button[aria-selected="true"], .mb-new-chat-actions > button' : ".mb-search-input";
    panel?.querySelector<HTMLElement>(focusTarget)?.focus({ preventScroll: true });
    function outside(event: Event) {
      if (!panel?.contains(event.target as Node) && !toggle?.contains(event.target as Node)) setThreadList(false);
    }
    function escape(event: KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented || document.querySelector("dialog[open]")) return;
      if (activePanel === ".mb-sidebar") setThreadList(false);
      else setRightOpen(false);
    }
    window.addEventListener("keydown", escape);
    if (!compact) {
      document.addEventListener("pointerdown", outside);
      document.addEventListener("focusin", outside);
    }
    return () => {
      window.removeEventListener("keydown", escape);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      requestAnimationFrame(() => {
        if (document.activeElement === document.body && opener instanceof HTMLElement && opener.isConnected) {
          opener.focus({ preventScroll: true });
        }
      });
    };
  }, [activePanel, compact]);

  return {
    shell, compact, sidebarOpen, sidebarClass, canPin, docked, togglePin, rightOpen, setRightOpen, toggleSidebar,
    closeThreadList: () => setThreadList(false),
  };
}

// A preview belongs to the conversation that opened it. Reopening the context
// panel after dismissing a temporary tool returns to the workbench.
export function useContextTabs(scope: string, rightOpen: boolean, setRightOpen: (open: boolean) => void) {
  const [tab, select] = useState<{ scope: string; name: MainBotSurfaceTab; revision: number; prdRevision?: number }>();
  const [selection, setSelection] = useState<{ scope: string; target: MainBotWorkflowPreviewTarget }>();
  const pinned = tab?.name && ["diff", "operations", "files"].includes(tab.name);
  const rightTab = tab && (pinned || tab.scope === scope) ? tab.name : "diff";
  useEffect(() => {
    if (!pinned && tab && (!rightOpen || tab.scope !== scope)) select(undefined);
    if (selection && selection.scope !== scope) setSelection(undefined);
  }, [rightOpen, scope, tab, pinned, selection]);

  function openRightTabByUser(name: MainBotSurfaceTab, prdRevision?: number) {
    select(prev => ({ scope, name, prdRevision, revision: (prev?.revision || 0) + 1 }));
    setRightOpen(true);
  }
  function setWorkflowPreviewTarget(target: MainBotWorkflowPreviewTarget | null) {
    setSelection(target ? { scope, target } : undefined);
  }
  function openWorkflow(target: MainBotWorkflowPreviewTarget) {
    setWorkflowPreviewTarget(target);
    openRightTabByUser("workflow");
  }
  function selectTool(name: MainBotSurfaceTab) {
    if (name === "workflow") setWorkflowPreviewTarget(null);
    openRightTabByUser(name);
  }
  return {
    prdRevision: tab?.scope === scope ? tab.prdRevision : undefined,
    rightTab, userActionRevision: tab?.revision || 0, openRightTabByUser, selectTool, openWorkflow,
    workflowPreviewTarget: selection?.scope === scope ? selection.target : null,
    setWorkflowPreviewTarget,
  };
}
