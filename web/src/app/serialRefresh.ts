// A notification during a read may describe a newer commit. Share one trailing
// read between all such callers. A poll alone never grows the queue.
export function serialRefresh(read: () => Promise<void>) {
  let running: Promise<void> | undefined;
  let queued: Promise<void> | undefined;
  function start() {
    queued = undefined;
    running = read().finally(() => { running = undefined; });
    return running;
  }
  return {
    refresh(): Promise<void> {
      if (queued) return queued;
      if (!running) return start();
      queued = running.then(start, start);
      return queued;
    },
    poll(): Promise<void> {
      return queued ?? running ?? start();
    },
  };
}
