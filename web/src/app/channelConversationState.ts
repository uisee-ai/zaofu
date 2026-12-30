import type { ChannelDetail } from "../api/types";

function messageIdentity(message: Record<string, unknown>): string {
  return String(message.message_id || message.event_id || "");
}

function mergeMessages(
  first: Array<Record<string, unknown>>,
  second: Array<Record<string, unknown>>,
): Array<Record<string, unknown>> {
  const byId = new Map<string | number, Record<string, unknown>>();
  for (const message of [...first, ...second]) {
    byId.set(messageIdentity(message) || byId.size, message);
  }
  return [...byId.values()];
}

function sameHistory(current: ChannelDetail, other: ChannelDetail): boolean {
  return current.channel_id === other.channel_id
    && (current.history_clear_event_id || "") === (other.history_clear_event_id || "");
}

export function historyCursor(detail: ChannelDetail): string {
  return detail.has_more ? detail.next_before || detail.page?.next_before || "" : "";
}

export function mergeChannelConversationPages(
  current: ChannelDetail,
  earlier: ChannelDetail,
): ChannelDetail {
  if (!sameHistory(current, earlier)) return current;
  const messages = mergeMessages(earlier.messages ?? [], current.messages ?? []);
  return {
    ...earlier,
    ...current,
    messages,
    has_more: earlier.has_more,
    next_before: earlier.next_before,
    page: {
      ...earlier.page,
      returned: messages.length,
    },
  };
}

// A burst or reconnect can advance the latest page beyond the last displayed
// message. Walk exclusive server cursors before publishing a single new window.
// Never join disjoint pages or transfer an old cursor across a history clear.
export async function bridgeChannelConversation(
  current: ChannelDetail | null,
  fresh: ChannelDetail,
  readBefore: (cursor: string) => Promise<ChannelDetail>,
  isCurrent: () => boolean,
): Promise<ChannelDetail> {
  const last = current?.messages?.at(-1);
  if (!current || !last || !sameHistory(current, fresh)) return fresh;
  const anchor = messageIdentity(last);
  if (!anchor || fresh.messages?.some(message => messageIdentity(message) === anchor)) return fresh;

  const visited = new Set<string>();
  const pages = [fresh];
  let cursor = historyCursor(fresh);
  while (cursor && !visited.has(cursor) && isCurrent()) {
    visited.add(cursor);
    const earlier = await readBefore(cursor);
    if (!isCurrent()) return fresh;
    if (!sameHistory(fresh, earlier)) return readBefore("");
    const rows = earlier.messages ?? [];
    const index = rows.findIndex(message => messageIdentity(message) === anchor);
    if (index >= 0) {
      const messages = [
        ...rows.slice(index),
        ...pages.reverse().flatMap(page => page.messages ?? []),
      ];
      return { ...fresh, messages };
    }
    pages.push(earlier);
    cursor = historyCursor(earlier);
  }
  // A missing anchor (e.g. replaced history) leaves the new page navigable.
  return fresh;
}

export function mergeChannelConversationRefresh(
  current: ChannelDetail | null,
  fresh: ChannelDetail,
): ChannelDetail {
  if (!current || !sameHistory(current, fresh)) return fresh;
  const currentMessages = current.messages ?? [];
  const pageLimit = Math.max(1, Number(current.page?.limit || 50));
  if (currentMessages.length <= pageLimit && (fresh.messages?.length ?? 0) <= pageLimit) return fresh;
  const last = currentMessages.at(-1);
  if (!last || !fresh.messages?.some(message => messageIdentity(message) === messageIdentity(last))) return fresh;

  const messages = mergeMessages(currentMessages, fresh.messages ?? []);
  return {
    ...fresh,
    messages,
    has_more: current.has_more,
    next_before: current.next_before,
    page: {
      ...fresh.page,
      ...current.page,
      returned: messages.length,
      has_more: current.has_more,
      next_before: current.next_before,
    },
  };
}
