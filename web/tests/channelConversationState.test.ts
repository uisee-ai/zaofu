import type { ChannelDetail } from "../src/api/types.js";
import {
  bridgeChannelConversation,
  mergeChannelConversationPages,
  mergeChannelConversationRefresh,
} from "../src/app/channelConversationState.js";

function assert(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

function detail(
  ids: string[],
  overrides: Partial<ChannelDetail> = {},
): ChannelDetail {
  return {
    channel_id: "ch-test",
    members: [],
    workflow_requests: [],
    messages: ids.map((message_id) => ({ message_id, text: message_id })),
    page: { limit: 2, returned: ids.length },
    ...overrides,
  };
}

const latest = detail(["m3", "m4"], { has_more: true, next_before: "m3" });
const earlier = detail(["m1", "m2"], { has_more: false, next_before: "" });
const expanded = mergeChannelConversationPages(latest, earlier);
assert(
  expanded.messages?.map((row) => row.message_id).join(",") === "m1,m2,m3,m4",
  "prepend should preserve chronological order",
);
assert(expanded.page?.returned === 4, "loaded page metadata should describe the merged window");

const refreshed = mergeChannelConversationRefresh(
  expanded,
  detail(["m4", "m5"], { has_more: true, next_before: "m4" }),
);
assert(
  refreshed.messages?.map((row) => row.message_id).join(",") === "m1,m2,m3,m4,m5",
  "a live refresh should retain already-loaded history and append new messages",
);
assert(refreshed.has_more === false, "a refresh should retain the oldest loaded cursor state");

const cleared = mergeChannelConversationRefresh(
  { ...expanded, history_clear_event_id: "clear-old" },
  detail(["m5"], { history_clear_event_id: "clear-new" }),
);
assert(
  cleared.messages?.map((row) => row.message_id).join(",") === "m5",
  "a history clear should discard the expanded pre-clear window",
);


const disjoint = detail(["m7", "m8"], { has_more: true, next_before: "m7" });
const pages = new Map([
  ["m7", detail(["m5", "m6"], { has_more: true, next_before: "m5" })],
  ["m5", detail(["m3", "m4"], { has_more: true, next_before: "m3" })],
]);
const requested: string[] = [];
const joined = await bridgeChannelConversation(expanded, disjoint, async cursor => {
  requested.push(cursor);
  return pages.get(cursor)!;
}, () => true);
const caughtUp = mergeChannelConversationRefresh(expanded, joined);
assert(requested.join(",") === "m7,m5", "follow exclusive cursors until the previous tail is found");
assert(caughtUp.messages?.map(row => row.message_id).join(",") === "m1,m2,m3,m4,m5,m6,m7,m8",
  "a burst must preserve order without repeating the overlap");
assert(!caughtUp.has_more && caughtUp.page?.returned === 8, "a complete joined window retains its start");

const partial = mergeChannelConversationRefresh(expanded, disjoint);
assert(partial === disjoint && partial.has_more, "unconnected windows keep the newest usable cursor");
let reads = 0;
const repeated = await bridgeChannelConversation(expanded, disjoint, async () => {
  reads++;
  return disjoint;
}, () => true);
assert(repeated === disjoint && reads === 1, "a repeated cursor must terminate reconciliation");

const reset = detail(["new"], { history_clear_event_id: "reset" });
const afterClear = await bridgeChannelConversation(expanded, disjoint, async cursor => {
  return cursor ? detail([], { history_clear_event_id: "reset" }) : reset;
}, () => true);
assert(mergeChannelConversationRefresh(expanded, afterClear) === reset,
  "a clear during backfill must discard the pre-clear window");
assert(mergeChannelConversationPages(reset, earlier) === reset, "ignore older history crossing a clear");
assert(mergeChannelConversationPages(expanded, detail(["foreign"], { channel_id: "another" })) === expanded,
  "ignore late pagination for another channel");

let selected = true;
let lateReads = 0;
await bridgeChannelConversation(expanded, disjoint, async cursor => {
  selected = false;
  lateReads++;
  return pages.get(cursor)!;
}, () => selected);
assert(lateReads === 1, "stop paginating after a channel switch");
console.log("channelConversationState tests passed");
