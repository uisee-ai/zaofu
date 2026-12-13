import { PanelTop, Maximize2, Minimize2, BookOpen, Brain, Camera, ChevronDown, Code2, FilePlus2, History, MessageSquareDashed, MoreHorizontal, Plus, Terminal, type LucideIcon } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { MainBotSurfaceTab } from "./types";

const tools = [
  ["prd", "View requirements", BookOpen],
  ["workflow", "Workflow history", History],
  ["checkpoints", "Snapshot history", Camera],
  ["memory", "Memory", Brain],
  ["side_chat", "Side chat", MessageSquareDashed],
  ["preview", "HTML preview", Code2],
] as const;

interface Props {
  onSelect: (tab: MainBotSurfaceTab) => void;
  workspace?: { active: boolean; toggle: () => void };
  focus?: { active: boolean; toggle: () => void };
  terminal?: { resume: boolean; open: () => void };
}

export function ChatToolsMenu({ onSelect, terminal, focus, workspace }: Props) {
  const { t, text } = useUiPreferences();
  const label = t(terminal ? "More chat actions" : "More context tools");
  const actions = tools.map(([tab, title, icon]) => ({
    icon, title: t(title), testId: "mb-menu-" + tab, select: () => onSelect(tab),
  }));
  if (terminal) actions.unshift({
    icon: Terminal, title: t(terminal.resume ? "Continue in Terminal" : "New terminal in this worktree"),
    testId: "mb-continue-terminal-btn", select: terminal.open,
  });

  if (workspace) actions.push({
    icon: PanelTop, title: t(workspace.active ? "Hide workspace tools" : "Show workspace tools"),
    testId: "mb-menu-workspace", select: workspace.toggle,
  });
  if (focus) actions.push({
    icon: focus.active ? Minimize2 : Maximize2,
    title: text(focus.active ? "chat.exitFocus" : "chat.enterFocus"),
    testId: "mb-menu-focus", select: focus.toggle,
  });
  return <ChatMenu label={label} icon={MoreHorizontal} actions={actions}
    testId={terminal ? "mb-header-more-btn" : "mb-surface-more-btn"} />;
}

export function NewChatActions({ onCreate }: { onCreate: (scope: "project" | "scratch") => void }) {
  const { t } = useUiPreferences();
  return (
    <div className="mb-new-chat-actions">
      <button type="button" className="mb-icon-btn" data-testid="mb-new-chat-btn"
        aria-label={t("New chat")} title={t("New chat")} onClick={() => onCreate("project")}>
        <Plus size={17} />
      </button>
      <ChatMenu label={t("New chat options")} icon={ChevronDown} testId="mb-new-chat-menu-btn"
        actions={[
          { icon: Plus, title: t("New project chat"), testId: "mb-new-project-btn", select: () => onCreate("project") },
          { icon: FilePlus2, title: t("New scratch chat"), testId: "mb-new-scratch-btn", select: () => onCreate("scratch") },
        ]} />
    </div>
  );
}

function ChatMenu({ label, icon: Trigger, testId, actions }: {
  label: string;
  icon: LucideIcon;
  testId: string;
  actions: { icon: LucideIcon; title: string; testId: string; select: () => void }[];
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    root.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus({ preventScroll: true });
    function outside(event: Event) {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [open]);

  function close() {
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  }
  return (
    <div className="mb-tools" ref={root} onKeyDown={event => {
      if (!open) {
        if (event.key === "ArrowDown") { event.preventDefault(); setOpen(true); }
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        close();
        return;
      }
      const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
      const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
      const next = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: buttons.length - 1 }[event.key];
      if (next !== undefined) {
        event.preventDefault();
        buttons[(next + buttons.length) % buttons.length].focus();
      }
    }}>
      <button ref={trigger} type="button" className={`mb-icon-btn ${open ? "is-active" : ""}`}
        data-testid={testId}
        aria-label={label} title={label} aria-haspopup="menu" aria-expanded={open}
        aria-controls={open ? id : undefined} onClick={() => setOpen(!open)}>
        <Trigger size={16} />
      </button>
      {open && <div id={id} className="mb-tools-menu" role="menu" aria-label={label}>
        {actions.map(({ icon: Icon, title, testId, select }) => (
          <button key={testId} data-testid={testId} type="button" role="menuitem" tabIndex={-1}
            onClick={() => { close(); select(); }}>
            <Icon size={15} aria-hidden="true" />{title}
          </button>
        ))}
      </div>}
    </div>
  );
}
