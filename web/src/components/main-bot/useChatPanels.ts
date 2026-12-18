import type { MainBotSurfaceTab, MainBotWorkflowPreviewTarget } from "./types";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

const compactQuery = "(max-width: 920px)";

export function useChatPanels() {
  const shell = useRef<HTMLDivElement>(null);
  const [compact, setCompact] = useState(() => window.matchMedia(compactQuery).matches);
  const [desktopList, setDesktopList] = useState(false);
  const [mobileList, setMobileList] = useState(false);
  const [focused, setFocused] = useState(false);
  const [rightRequested, requestRight] = useState(false);
  const rightOpen = rightRequested;
  const setRightOpen = useCallback((next: boolean) => {
    if (next) setFocused(false);
    requestRight(next);
  }, []);
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.repeat || document.querySelector('dialog[open], [role="dialog"], [role="menu"], [role="listbox"]')) return;
      if (event.altKey && event.shiftKey && event.code === "KeyF" && !event.ctrlKey && !event.metaKey && !compact) {
        event.preventDefault();
        setFocused(value => !value);
      } else if (event.key === "Escape" && focused) {
        setFocused(false);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [focused, compact]);
  const [roomForBoth, setRoomForBoth] = useState(false);
  const sidebarOpen = compact ? mobileList && !rightOpen : desktopList && (!rightOpen || roomForBoth);
  const activePanel = compact && (rightOpen ? ".mb-right-surface" : sidebarOpen && ".mb-sidebar");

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

  function toggleSidebar() {
    setFocused(false);
    if (focused) {
      requestRight(false);
      if (compact) setMobileList(true);
      else setDesktopList(true);
      return;
    }
    if (compact) {
      setMobileList(open => !open);
      return;
    }
    if (rightOpen && !roomForBoth) setRightOpen(false);
    setDesktopList(!sidebarOpen);
  }

  useEffect(() => {
    const media = window.matchMedia(compactQuery);
    function resize() {
      setCompact(media.matches);
      setFocused(false);
      setMobileList(false);
    }
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);

  useLayoutEffect(() => {
    if (!activePanel) return;
    const toggle = shell.current?.querySelector<HTMLElement>(".mb-thread-toggle");
    const opener = activePanel === ".mb-sidebar" ? toggle : document.activeElement;
    const panel = shell.current?.querySelector(activePanel);
    panel?.querySelector<HTMLElement>('button[aria-selected="true"], .mb-new-chat-actions > button')?.focus({ preventScroll: true });
    function escape(event: KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented || document.querySelector("dialog[open]")) return;
      if (activePanel === ".mb-sidebar") setMobileList(false);
      else setRightOpen(false);
    }
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("keydown", escape);
      requestAnimationFrame(() => {
        if (document.activeElement === document.body && opener instanceof HTMLElement && opener.isConnected) {
          opener.focus({ preventScroll: true });
        }
      });
    };
  }, [activePanel]);

  return {
    shell, compact, sidebarOpen, rightOpen, setRightOpen, focused,
    headerPanels: {
      compact, focused, sidebarOpen: sidebarOpen && !focused, rightOpen: rightOpen && !focused,
      onToggleSidebar: toggleSidebar,
      onToggleRight: () => setRightOpen(focused || !rightOpen),
      onToggleFocus: () => setFocused(value => !value),
    },
    closeMobileList: () => setMobileList(false),
  };
}

export type PrdReply = { turnId: string; markdown: string };

// A preview belongs to the conversation that opened it. Reopening the context
// panel after dismissing a temporary tool returns to the workbench.
export function useContextTabs(scope: string, rightOpen: boolean, setRightOpen: (open: boolean) => void) {
  const [tab, select] = useState<{ scope: string; name: MainBotSurfaceTab; revision: number; prdRevision?: number; prdReply?: PrdReply }>();
  const [selection, setSelection] = useState<{ scope: string; target: MainBotWorkflowPreviewTarget }>();
  const pinned = tab?.name && ["diff", "operations", "files"].includes(tab.name);
  const rightTab = tab && (pinned || tab.scope === scope) ? tab.name : "diff";
  useEffect(() => {
    if (!pinned && tab && (!rightOpen || tab.scope !== scope)) select(undefined);
    if (selection && selection.scope !== scope) setSelection(undefined);
  }, [rightOpen, scope, tab, pinned, selection]);

  function openRightTabByUser(name: MainBotSurfaceTab, prdRevision?: number, prdReply?: PrdReply) {
    select(prev => ({ scope, name, prdRevision, prdReply, revision: (prev?.revision || 0) + 1 }));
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
    prdReply: tab?.scope === scope ? tab.prdReply : undefined,
    prdRevision: tab?.scope === scope ? tab.prdRevision : undefined,
    rightTab, userActionRevision: tab?.revision || 0, openRightTabByUser, selectTool, openWorkflow,
    workflowPreviewTarget: selection?.scope === scope ? selection.target : null,
    setWorkflowPreviewTarget,
  };
}
