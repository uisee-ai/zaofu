import { useChatAccess } from "../../app/navigationReads";
import { useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowLeft, ArrowUp, Check, ChevronDown, FileDiff, FolderGit2, GitBranch, GitBranchPlus, Play, Search } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import { GitDialog } from "../integrations/Repositories";
import { CheckoutPopover } from "./CheckoutPopover";
import { CheckoutService } from "./CheckoutService";
import type { ChatCheckoutState } from "./CheckoutBar";
import "./CheckoutMenu.css";

type View = "menu" | "branches" | "worktrees" | "new" | "pull" | "push" | "service";

export function CheckoutMenu({ state, disabled, onOpenDiff }: {
  state: ChatCheckoutState; disabled: boolean; onOpenDiff: () => void;
}) {
  const { t } = useUiPreferences();
  const access = useChatAccess();
  const { selected, catalog, project, thread } = state;
  const [opened, setOpened] = useState<{ access: typeof access; view: View } | null>(null);
  const view = opened?.access === access ? opened.view : null;
  const show = (next: View | null) => setOpened(next ? { access, view: next } : null);
  const [query, setQuery] = useState("");
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (disabled) setOpened(null); }, [disabled]);
  if (!catalog || !selected) return null;
  const branch = selected.branch || `HEAD · ${selected.head.slice(0, 8)}`;
  const close = (focus = true) => {
    show(null);
    if (focus) trigger.current?.focus({ preventScroll: true });
  };
  const menu = view === "menu";
  const searching = view === "branches";
  const title = searching ? t("Switch branch") : view === "new" ? t("New branch and worktree…")
    : view === "worktrees" ? t("Manage worktrees") : t("Branch");
  const choices = searching ? catalog.branches.filter(name => name.toLowerCase().includes(query.trim().toLowerCase())) : [];

  return <>
    <button ref={trigger} className="mb-checkout-select mb-branch-trigger" type="button"
      aria-label={`${t("Branch")} · ${branch}`} title={branch} aria-haspopup="menu" aria-expanded={menu}
      disabled={disabled || !access.ready} onClick={() => show(view ? null : "menu")}
      onKeyDown={e => { if (e.key === "ArrowDown") { e.preventDefault(); show("menu"); } }}>
      <GitBranch size={14} /><span>{branch}</span><ChevronDown size={12} />
    </button>
    {(menu || searching || view === "worktrees" || view === "new") && !disabled && (
      <CheckoutPopover key={view} anchor={trigger} menu={menu} label={title} dismiss={close} className="mb-branch-panel">
        {menu ? <>
          <header><GitBranch size={14} /><strong>{branch}</strong></header>
          <button type="button" role="menuitem" tabIndex={-1} onClick={() => { setQuery(""); show("branches"); }}>
            <GitBranch size={15} />{t("Switch branch")}
          </button>
          <button type="button" role="menuitem" tabIndex={-1} onClick={() => show("new")}>
            <GitBranchPlus size={15} />{t("New branch and worktree…")}
          </button>
          <button type="button" role="menuitem" tabIndex={-1} onClick={() => show("worktrees")}>
            <FolderGit2 size={15} />{t("Manage worktrees")}<small>{catalog.worktrees.length}</small>
          </button>
          <hr />
          <button type="button" role="menuitem" tabIndex={-1} onClick={() => show("pull")}><ArrowDown size={15} />Pull</button>
          <button type="button" role="menuitem" tabIndex={-1} onClick={() => show("push")}><ArrowUp size={15} />Push</button>
          <button type="button" role="menuitem" tabIndex={-1} onClick={() => { close(); onOpenDiff(); }}>
            <FileDiff size={15} />{t("View changes")}
          </button>
        </> : <>
          <header><button type="button" aria-label={t("Back")} onClick={() => show("menu")}><ArrowLeft size={15} /></button>
            <strong>{title}</strong></header>
          {searching && <>
            <label className="mb-branch-search"><Search size={14} />
              <input data-initial-focus type="search" aria-label={t("Search branches")} placeholder={t("Search branches")}
                value={query} onChange={e => setQuery(e.target.value)} />
            </label>
            {!choices.length && <p>{t("No matching branches")}</p>}
            {choices.map(name => <button type="button" key={name} aria-pressed={name === selected.branch}
              onClick={() => { close(); if (name !== selected.branch) void state.branch(name); }}>
              {name === selected.branch ? <Check size={15} /> : <GitBranch size={15} />}<span>{name}</span>
            </button>)}
          </>}
          {view === "worktrees" && <>
            {catalog.host && <p>{catalog.host}</p>}
            {catalog.worktrees.map(tree => <button key={tree.id} type="button" aria-pressed={tree.id === selected.id}
              onClick={() => { close(); if (tree.id !== selected.id) void state.choose(tree.id); }}>
              {tree.id === selected.id ? <Check size={15} /> : <FolderGit2 size={15} />}
              <span>{tree.branch || tree.head.slice(0, 8)}<small>{tree.path}</small></span>
            </button>)}
            <hr />
            <button type="button" onClick={() => show("new")}><GitBranchPlus size={15} />{t("New branch and worktree…")}</button>
            <button type="button" onClick={() => show("service")}><Play size={15} />{t("Worktree service")}</button>
          </>}
          {view === "new" && <form className="mb-branch-form" onSubmit={e => {
            e.preventDefault();
            const name = String(new FormData(e.currentTarget).get("branch") || "").trim();
            if (name) { close(); void state.branch(name, true); }
          }}>
            <label>{t("New branch from")} <strong>{branch}</strong>
              <input required data-initial-focus name="branch" aria-label={t("New branch name")} autoComplete="off" />
            </label>
            <footer>
              <button type="button" onClick={() => close()}>{t("Cancel")}</button>
              <button type="submit">{t("Create and select")}</button>
            </footer>
          </form>}
        </>}
      </CheckoutPopover>
    )}
    {(view === "pull" || view === "push") && !disabled &&
      <GitDialog direction={view} project={project} checkout={selected.id} close={() => close()} updated={() => void state.refresh()} />}
    {access.ready && <CheckoutService key={access.revision} project={project} thread={thread} checkout={selected} branch={branch} disabled={disabled}
      onOpen={state.setOpenedService} expanded={view === "service"} setExpanded={open => show(open ? "service" : null)}
      fallback={trigger} />}
  </>;
}
