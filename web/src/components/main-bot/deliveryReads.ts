type Slot = { current: AbortController | undefined };

export function beginDeliveryRead(
  slot: Slot, trigger: "poll" | "refresh", onTimeout: () => void, deadlineMs = 60_000,
) {
  // A terminal dossier can take longer to read than the polling interval.
  if (trigger === "poll" && slot.current) return;
  slot.current?.abort();
  const controller = new AbortController();
  slot.current = controller;
  const timer = setTimeout(() => {
    controller.abort();
    onTimeout();
  }, deadlineMs);
  function finish() {
    clearTimeout(timer);
    if (slot.current === controller) slot.current = undefined;
  }
  controller.signal.addEventListener("abort", finish, {once: true});
  return {signal: controller.signal, finish};
}
