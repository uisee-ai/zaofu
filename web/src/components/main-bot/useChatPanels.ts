import type { MainBotSurfaceTab, MainBotWorkflowPreviewTarget } from "./types";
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
