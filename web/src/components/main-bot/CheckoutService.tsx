import { useEffect, useRef, useState, type RefObject } from "react";
import { CheckCircle2, Circle, Play, RefreshCw, X } from "lucide-react";
import { changeService, readService, readServiceSummary, type ServiceSummary, type ServiceAction, type ServiceBinding, type ServiceStatus } from "../../api/mainBotServiceClient";
import type { ChatWorktree } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { CheckoutPopover } from "./CheckoutPopover";
import "./CheckoutService.css";

type Props = {
  project: string;
  thread: string;
  checkout: ChatWorktree;
  branch: string;
  disabled: boolean;
  expanded: boolean;
  setExpanded: (open: boolean) => void;
  fallback: RefObject<HTMLButtonElement>;
  onOpen: (service: ServiceBinding | null) => void;
};

export function CheckoutService({ project, thread, checkout: selected, branch, onOpen, disabled,
  expanded, setExpanded, fallback }: Props) {
  const checkout = selected.id;
  const { t } = useUiPreferences();
  const [summary, setSummary] = useState<ServiceSummary>();
  const [data, setData] = useState<ServiceStatus>();
  const [error, setError] = useState("");
  const [pending, setPending] = useState<"prepare" | "start">();
  const [remember, setRemember] = useState(false);
  const [logs, setLogs] = useState(false);
  const [busy, setBusy] = useState(false);
  const revision = useRef(0);
  const approved = useRef(new Set<string>());
  const trigger = useRef<HTMLButtonElement>(null);
  const visible = summary?.has_start || summary?.running;
  const anchor = visible ? trigger : fallback;

  function close(restoreFocus = true) {
    setExpanded(false);
    setPending(undefined);
    if (restoreFocus) anchor.current?.focus({ preventScroll: true });
  }

  useEffect(() => {
    setLogs(false);
    setData(undefined);
    setPending(undefined);
    setError("");
    if (expanded && !busy) void refresh();
  }, [expanded]);

  // The checkout catalog refreshes on focus, after a turn and after Git operations.
  useEffect(() => {
    if (expanded) return;
    const controller = new AbortController();
    let timer: number | undefined;
    function update() {
      const { signal } = controller;
      readServiceSummary(project, checkout, signal).then(next => {
        if (signal.aborted || next.checkout_id !== checkout) return;
        setSummary(next);
        if (next.running) timer = window.setTimeout(update, 15000);
      }).catch(() => { if (!signal.aborted) setSummary(undefined); });
    }
    update();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [project, selected, expanded]);

  useEffect(() => () => { revision.current++; }, []);

  function display(next: ServiceStatus) {
    setData(next);
    setSummary({ checkout_id: next.checkout_id, has_start: !!next.start.command, running: next.running, port: next.port });
  }

  async function refresh(open = false) {
    const ticket = ++revision.current;
    try {
      const next = await readService(project, checkout);
      if (ticket !== revision.current) return;
      if (next.checkout_id !== checkout) throw new Error(t("Select a Git workspace first."));
      display(next);
      setError("");
      if (open) {
        if (!next.url || !next.pid || !next.running || next.service_id !== data?.service_id) {
          throw new Error(t("Service changed. Check the address and open it again."));
        }
        const { service_id, checkout_id, url, head, source_digest, pid, cwd } = next;
        onOpen({ service_id, checkout_id, url, head, source_digest, pid, cwd });
        close();
      }
    } catch (err) {
      if (ticket === revision.current) {
        setError(err instanceof Error ? err.message : t("Action failed"));
        if (!open) setData(undefined);
      }
    }
  }

  useEffect(() => {
    if (!expanded || busy || !data?.running || data.url) return;
    const timer = setTimeout(() => void refresh(), 1500);
    return () => clearTimeout(timer);
  }, [expanded, busy, data]);

  async function act(action: ServiceAction) {
    if (disabled || busy || !data) return;
    if (action !== "stop" && data[action].command && !approved.current.has(data[action].digest) && !pending) {
      setRemember(false);
      setPending(action);
      return;
    }
    const ticket = ++revision.current;
    setBusy(true);
    setError("");
    try {
      const next = await changeService(project, data, action, thread);
      if (ticket !== revision.current) return;
      if (next.checkout_id !== checkout) throw new Error(t("Select a Git workspace first."));
      if (pending && remember) approved.current.add(data[pending].digest);
      display(next);
      if (action === "stop") onOpen(null);
      if (action === "start" && !next.running) setLogs(true);
    } catch (err) {
      if (ticket !== revision.current) return;
      // A stale confirmation or an uncertain response can only refresh, never rerun.
      const current = await readService(project, checkout).catch(() => undefined);
      if (ticket !== revision.current) return;
      if (current?.checkout_id === checkout) display(current);
      else setData(undefined);
      setError(err instanceof Error ? err.message : t("Action failed"));
    } finally {
      if (ticket === revision.current) {
        setBusy(false);
        setPending(undefined);
      }
    }
  }

  function step(done: boolean, label: string) {
    return <span data-done={done}>{done ? <CheckCircle2 size={14} /> : <Circle size={14} />}{t(label)}</span>;
  }

  const port = summary?.running && summary.port ? `:${summary.port}` : "";
  return <>
    {visible && <button type="button" className="mb-service-trigger" ref={trigger} aria-expanded={expanded}
      aria-haspopup="dialog" title={t("Preview")} aria-label={[t("Preview"), port].filter(Boolean).join(" ")}
      disabled={disabled} onClick={() => expanded ? close() : setExpanded(true)}>
      {summary?.running ? <i aria-hidden="true" /> : <Play size={13} />}{port || t("Preview")}
    </button>}
    {expanded && <CheckoutPopover anchor={anchor} className="mb-service-panel" label={t("Worktree service")} dismiss={close}>
      <header>
        <strong>{branch}</strong>
        <button type="button" aria-label={t("Refresh")} disabled={busy || !!pending} onClick={() => { setData(undefined); void refresh(); }}><RefreshCw size={13} /></button>
        <button type="button" aria-label={t("Close service panel")} onClick={() => close()}><X size={15} /></button>
      </header>
      {data && <>
        <code>{data.cwd}</code>
        <div className="mb-service-steps">
          {step(true, "Worktree created")}
          {step(data.ready, data.ready ? "Environment ready" : "Environment pending")}
          {step(!!data.url, data.url ? "Service reachable" : data.running ? "Address unconfirmed" : "Service stopped")}
        </div>
        {data.running && <code>PID {data.pid} · {data.url || `PORT ${data.port}`}</code>}
        {data.setup_issue && <span role="alert">{data.setup_issue}</span>}
        {data.exit_code != null && <span role="alert">{t("Command exited. Check the logs.")} ({data.exit_code})</span>}
        {pending ? <>
          <strong>{data[pending].origin} · {data[pending].digest.slice(0, 12)}</strong>
          <pre>{data[pending].command}</pre>
          <p>{t(pending === "prepare"
            ? "Runs Bash here with your user permissions. It can download dependencies and modify files."
            : "Runs this shell command with your user permissions. It can modify files and open network ports. Use HOST=127.0.0.1 and PORT for the local service.")}</p>
          <label><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
            {t("Remember for this worktree and version until I switch away")}</label>
          <footer>
            <button type="button" disabled={busy || disabled} onClick={() => void act(pending)}>{t("Run command")}</button>
            <button type="button" disabled={busy} onClick={() => setPending(undefined)}>{t("Cancel")}</button>
          </footer>
        </> : <>
          {!data.start.command && <p>{t("No launch command detected for this worktree. Auto-detection checks package.json for dev or start. For other projects, run the project command in a terminal. The Dashboard stays available.")}</p>}
          {!data.ready && data.required.length > 0 && <code>{data.required.join(", ")}</code>}
          <footer>
            <button type="button" disabled={busy || disabled || data.running || !!data.setup_issue} onClick={() => void act("prepare")}>{t("Prepare environment")}</button>
            <button type="button" disabled={busy || disabled || !data.ready || !data.start.command || data.running}
              onClick={() => void act("start")}>{t("Start")}</button>
            <button type="button" disabled={busy || disabled || !data.url} onClick={() => void refresh(true)}>{t("Open")}</button>
            <button type="button" aria-expanded={logs} disabled={busy} onClick={() => { setLogs(!logs); if (!logs) void refresh(); }}>{t("Logs")}</button>
            <button type="button" disabled={busy || disabled || !data.running} onClick={() => void act("stop")}>{t("Stop")}</button>
          </footer>
          {logs && <pre>{data.log || t("No output yet")}</pre>}
        </>}
      </>}
      {(busy || (!data && !error)) && <span role="status">{t("Loading…")}</span>}
      {error && <span role="alert">{error.includes("environment holder inspection requires Linux procfs")
        ? t("This host cannot verify that the environment is idle. Setup requires Linux procfs. You can keep editing.")
        : error}</span>}
    </CheckoutPopover>}
  </>;
}
