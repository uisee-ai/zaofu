import { lazy, Suspense, useEffect, useState, type FunctionComponent, type ComponentProps } from "react";
import { getTaskReadingRecord } from "../api/client";
import type { Task } from "../api/types";
import { useUiPreferences } from "./UiPreferences";

function RouteLoadFailure() {
  const { t } = useUiPreferences();
  return (
    <section className="subsection route-loading" role="alert">
      <h2>{t("Could not load this view")}</h2>
      <p className="muted">{t("Check your connection and reload to get the latest version. Unsaved changes may be lost.")}</p>
      <button type="button" className="primary-action" onClick={() => window.location.reload()}>
        {t("Reload page")}
      </button>
    </section>
  );
}

// An open tab can reference a hashed module removed by a newer build.
// Keep the shell usable and let the operator decide when it is safe to reload.
export function lazyRoute<P extends object>(load: () => Promise<{ default: FunctionComponent<P> }>) {
  return lazy(() => load().catch((error: unknown) => {
    if (!(error instanceof Error) || !/dynamically imported module|importing a module script|preload CSS/i.test(error.message)) {
      throw error;
    }
    return { default: RouteLoadFailure };
  }));
}

export const WelcomeWizard = lazyRoute(async () => ({
  default: (await import("../components/workspace/WelcomeWizard")).WelcomeWizard,
}));
export const OverviewDashboard = lazyRoute(async () => ({
  default: (await import("../components/overview/OverviewDashboard")).OverviewDashboard,
}));
export const SettingsRoute = lazyRoute(async () => ({
  default: (await import("../components/settings/SettingsPage")).SettingsPage,
}));
const loadInbox = () => import("../components/delivery-trace/PlanApprovalPanel");
const loadSchedules = () => import("../components/automations/ScheduleCenter");
const loadWorkItems = () => import("../components/integrations/WorkItems");
const Schedules = lazyRoute(loadSchedules);
const WorkItems = lazyRoute(loadWorkItems);
export const PlanApprovalPanel = lazyRoute(async () => ({ default: (await loadInbox()).PlanApprovalPanel }));

// Warm only the route module on navigation intent. Data requires an actual navigation.
export function preloadWorkspacePage(page: string) {
  const load = page === "inbox" ? loadInbox : page === "automations" ? loadSchedules
    : page === "issues" || page === "features" ? loadWorkItems : undefined;
  void load?.().catch(() => undefined);
}
export const TerminalDrawer = lazyRoute(() => import("../components/terminal/TerminalDrawer"));

const LazyMainBotPage = lazyRoute(async () => ({
  default: (await import("../components/main-bot/MainBotPage")).MainBotPage,
}));
const LazyChannelPage = lazyRoute(async () => ({
  default: (await import("../components/channel/ChannelPage")).ChannelPage,
}));
const LazyTaskReader = lazyRoute(async () => ({
  default: (await import("../components/kanban/TaskReader")).TaskReader,
}));
const LazyOrchestratorPanel = lazyRoute(async () => ({
  default: (await import("../components/orchestrator/OrchestratorPanel")).OrchestratorPanel,
}));
const LazyProjectionPage = lazyRoute(async () => ({
  default: (await import("../components/projection/ProjectionPage")).ProjectionPage,
}));
const LazyTracesPage = lazyRoute(async () => ({
  default: (await import("../components/traces/TracesPage")).TracesPage,
}));

function RouteLoading({ label }: { label: string }) {
  return (
    <section aria-busy="true" className="subsection route-loading">
      <p className="muted">Loading {label}...</p>
    </section>
  );
}

export function MainBotRoute(props: ComponentProps<typeof LazyMainBotPage>) {
  return <Suspense fallback={<RouteLoading label="Chat" />}><LazyMainBotPage {...props} /></Suspense>;
}

export function ChannelRoute(props: ComponentProps<typeof LazyChannelPage>) {
  return <Suspense fallback={<RouteLoading label="channel" />}><LazyChannelPage {...props} /></Suspense>;
}

export function TaskReaderRoute(props: ComponentProps<typeof LazyTaskReader>) {
  const { projectId, selectedTaskId, detail } = props;
  const [record, setRecord] = useState<Task | null>(null);
  const hasDetail = Boolean(detail);
  useEffect(() => {
    if (!projectId || !selectedTaskId || hasDetail) return;
    const controller = new AbortController();
    void getTaskReadingRecord(selectedTaskId, projectId, controller.signal)
      .then(task => { if (!controller.signal.aborted && task.id === selectedTaskId) setRecord(task); })
      .catch(() => { /* The full detail request owns the reader's error and retry. */ });
    return () => controller.abort();
  }, [projectId, selectedTaskId, hasDetail]);
  // Board rows can carry live progress while the lightweight record supplies
  // the canonical contract. The full detail takes precedence once available.
  const task = record ? { ...record, ...props.task, contract: record.contract } : props.task;
  return <Suspense fallback={<p role="status">正在打开任务…</p>}><LazyTaskReader {...props} task={task} /></Suspense>;
}

export function OrchestratorRoute(props: ComponentProps<typeof LazyOrchestratorPanel>) {
  return <Suspense fallback={<RouteLoading label="zaofu" />}><LazyOrchestratorPanel {...props} /></Suspense>;
}

export function ProjectionRoute(props: ComponentProps<typeof LazyProjectionPage>) {
  const { page, activeProjectId, actionReady } = props;
  if (page === "automations") {
    return <Suspense fallback={null}>
      <Schedules key={activeProjectId} project={activeProjectId} actionReady={actionReady} />
    </Suspense>;
  }
  if (page === "issues" || page === "features") {
    return <Suspense fallback={null}>
      <WorkItems key={activeProjectId} project={activeProjectId} view={page}
        onOpenPage={props.onOpenPage} onDiscuss={props.onDiscussWork}
        snapshot={props.snapshot} writable={actionReady} onSelectTask={props.onSelectTask} />
    </Suspense>;
  }
  return <Suspense fallback={<RouteLoading label="workspace view" />}><LazyProjectionPage {...props} /></Suspense>;
}

export function TracesRoute(props: ComponentProps<typeof LazyTracesPage>) {
  return <Suspense fallback={<RouteLoading label="traces" />}><LazyTracesPage {...props} /></Suspense>;
}
