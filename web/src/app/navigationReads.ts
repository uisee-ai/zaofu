import { createContext, useContext, useLayoutEffect, useMemo, useRef } from "react";
import { ChatReadAccess, getInboxCount, getOperatorInbox, invalidateProjectReadCache } from "../api/client";
import { scheduleApi, type Overview } from "../components/automations/scheduleModel";
import { integrationRequest } from "../api/integrations";
import type { Integrations } from "../components/integrations/api";
import type { PageId } from "./sharedTypes";

// One entry per view in the active workspace. A snapshot is only for display
// until the view's own request has revalidated it.
export class ViewRead<T> {
  private snapshot?: { data: T; at: number };
  private pending?: Promise<T>;
  private incoming?: Promise<T>;
  private controller?: AbortController;

  constructor(private fetchData: (signal: AbortSignal) => Promise<T>) {}

  peek() {
    if (this.snapshot && Date.now() - this.snapshot.at < 15_000) return this.snapshot.data;
    return undefined;
  }

  invalidate() {
    this.controller?.abort();
    this.pending = undefined;
    this.incoming = undefined;
    this.snapshot = undefined;
  }

  loading() { return !!this.pending; }

  read() {
    if (this.pending) return this.pending;
    this.controller = new AbortController();
    const request = this.fetchData(this.controller.signal).then(data => {
      if (this.pending === request) this.snapshot = { data, at: Date.now() };
      return data;
    }, error => {
      if (this.pending === request) this.snapshot = undefined;
      throw error;
    }).finally(() => {
      if (this.pending === request) this.pending = undefined;
    });
    this.pending = request;
    return request;
  }

  // Keep even a fast response until the lazy component mounts.
  begin() {
    this.incoming = this.read();
    void this.incoming.catch(() => undefined);
  }

  take() {
    const request = this.incoming;
    if (!request) return this.read();
    // Effects can replay in the same turn even if the response beat the module.
    queueMicrotask(() => {
      if (this.incoming === request) this.incoming = undefined;
    });
    return request;
  }
}

function createReads(project: string, writable: boolean) {
  const chatAccess = new ChatReadAccess(writable);
  return {
    chatAccess,
    count: new ViewRead(signal => getInboxCount(project, signal, chatAccess)),
    inbox: new ViewRead(signal => getOperatorInbox(project, signal, chatAccess)),
    schedules: new ViewRead(signal => scheduleApi<Overview>(project, undefined, "", undefined, signal)),
    work: new ViewRead(signal => integrationRequest<Integrations>(project, undefined, signal)),
    scroll: new Map<string, number>(),
  };
}

export const NavigationReads = createContext<ReturnType<typeof createReads> | null>(null);

const guestAccess = new ChatReadAccess(false);

export function useChatAccess() {
  return useContext(NavigationReads)?.chatAccess ?? guestAccess;
}

export function useNavigationReads(project: string, access: string, page: PageId, writable: boolean) {
  const reads = useMemo(() => createReads(project, !!access && writable), [project, access, writable]);
  const previous = useRef({ project, access });
  useLayoutEffect(() => {
    const prior = previous.current;
    // Effect replay on mount must not invalidate the initial in-flight read.
    if (prior.project && (project !== prior.project || (prior.access && access !== prior.access))) {
      invalidateProjectReadCache(prior.project);
    }
    previous.current = { project, access };
  }, [project, access]);
  useLayoutEffect(() => () => {
    reads.inbox.invalidate();
    reads.count.invalidate();
    reads.schedules.invalidate();
    reads.work.invalidate();
  }, [reads]);
  const work = page === "issues" || page === "features";
  const route = work ? "issues" : page;
  useLayoutEffect(() => {
    if (!project || !access) return;
    if (route === "inbox") reads.inbox.begin();
    if (route === "automations" && !new URLSearchParams(location.search).get("occurrence")) reads.schedules.begin();
    if (route === "issues" && writable) reads.work.begin();
  }, [reads, project, access, route, writable]);
  return reads;
}

// Restore the list, never the whole document or a different project's pane.
export function useListPosition(key: string, ready: boolean, parent = false) {
  const reads = useContext(NavigationReads);
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (!reads || !ready) return;
    const node = parent ? ref.current?.closest<HTMLElement>(".projection-scroll") : ref.current;
    if (!node) return;
    node.scrollTop = reads.scroll.get(key) ?? 0;
    return () => { reads.scroll.set(key, node.scrollTop); };
  }, [key, ready, reads, parent]);
  return ref;
}
