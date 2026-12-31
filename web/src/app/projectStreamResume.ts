export const RECENT_EVENT_LIMIT = 120;

// A reopened stream may have no events to replay. Let the mounted project
// projections reconcile even when the recent event window looks unchanged.
const listeners = new Set<(project: string, gapRecovered: boolean) => void>();

export function notifyStreamResume(project: string, gapRecovered = false) {
  for (const listener of listeners) listener(project, gapRecovered);
}

export function onStreamResume(project: string, refresh: (gapRecovered: boolean) => void) {
  const listener = (current: string, gapRecovered: boolean) => {
    if (current === project) refresh(gapRecovered);
  };
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
