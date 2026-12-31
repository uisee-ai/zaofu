import { cachedGetJson, clearGetCache } from "../src/api/queryClient.js";
import { mergePage } from "../src/api/pageSync.js";
import { changesPage, notifyPageEvent, onPageChange } from "../src/app/pageChanges.js";
import { isTaskBusinessEvent } from "../src/app/refreshEventPolicy.js";
import { notifyStreamResume } from "../src/app/projectStreamResume.js";

function assert(ok: unknown, why: string) { if (!ok) throw new Error(why); }
const base = { items: [{ id: 1 }, { id: 2 }, { id: 3 }], project: "a", expired: true };
const patch = { keep: ["project"], changed: { total: 3 }, lists: { items: [2, { id: 4 }, 0] } };
const current = mergePage(base, patch);
assert(JSON.stringify(current?.items) === '[{"id":3},{"id":4},{"id":1}]', "deletions and moves");
assert(current && !("expired" in current), "omitted fields must be removed");
assert(mergePage(base, { ...patch, lists: { items: [3] } }) === null, "missing row must reset");
assert(mergePage(base, { ...patch, keep: ["missing"] }) === null, "missing field must reset");

const op = { generated_at: "a", operations: [{ generated_at: "a", proof: "ok" }] };
const clockChange = (times: string[]) => mergePage({ op }, { changed: {}, lists: {}, keep: [],
  times: { op: { generated_at: "b", operations: times } } });
assert(JSON.stringify(clockChange(["c"])?.op) === JSON.stringify({
  generated_at: "b", operations: [{ generated_at: "c", proof: "ok" }],
}), "projection clocks update without replacing evidence");
assert(op.operations[0].generated_at === "a" && !clockChange([]), "timestamp patches are immutable and validate row counts");

let call = 0;
const saved = globalThis.fetch;
globalThis.fetch = async (_url, init) => {
  call++;
  const after = new Headers(init?.headers).get("x-zf-after");
  assert(after === (call === 2 ? "first" : call === 3 ? "next" : null), "scope or reset leaked cursor");
  const changed = call === 2 || call === 3;
  return new Response(JSON.stringify(changed ? patch : base), { headers: {
    "X-ZF-Cursor": changed ? "next" : "first",
    ...(changed ? { "X-ZF-Base": call === 2 ? "first" : "lost" } : {}),
  } });
};
try {
  const url = "/api/projects/a/workflow-requests";
  const read = (path = url) => cachedGetJson<typeof base>(path, { ttlMs: 0 });
  const first = await read();
  first.items[2].id = 8;
  assert((await read()).items[0].id === 3, "callers cannot mutate the retained generation");
  assert((await read()).items[0].id === 1 && call === 4, "bad base retries once with no cursor");
  await read("/api/projects/b/workflow-requests");
  clearGetCache("/api/projects/a");
  await read();
} finally {
  clearGetCache(); globalThis.fetch = saved;
}

for (const type of ["channel.question.opened", "channel.archived", "run.delivery.reviewed", "kanban.agent.plan.answered", "agent.session.interaction.answered"]) {
  assert(changesPage("inbox", type), type + " must reconcile inbox");
}
for (const type of ["plan.approval.requested", "plan.approved", "plan.rejected", "approval.resolved",
  "fanout.cancelled", "plan.artifact_package.superseded", "plan.artifact_package.admitted",
  "goal.closure.blocked", "runtime.attention.needed"]) {
  assert(changesPage("workflow", type) && changesPage("inbox", type), type + " must refresh both review views");
}
assert(!changesPage("workflow", "plan.progress.delta"), "streaming plan text is not a decision");
assert(!changesPage("inbox", "channel.message.stream.delta"), "streaming text does not affect approvals");
assert(isTaskBusinessEvent("worker.progress") && !isTaskBusinessEvent("worker.heartbeat"), "refresh focused task progress");
assert(changesPage("board", "run.completed"), "run completion must refresh the board");
let visits = 0;
let release!: () => void;
const blocked = new Promise<void>(resolve => { release = resolve; });
const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const stop = onPageChange("a", "inbox", async () => { visits++; await blocked; });
notifyPageEvent("b", "approval.requested");
notifyPageEvent("a", "worker.heartbeat");
await delay(430);
assert(!visits, "other projects and unrelated events must not invalidate inbox");
for (let i = 0; i < 6; i++) { notifyPageEvent("a", "inbox.item.read"); await delay(100); }
assert(visits === 1, "a steady stream must not postpone the first read");
notifyStreamResume("a", true);
release();
await delay(460);
assert(visits === 2, "gap and in-flight changes must coalesce once");
notifyPageEvent("a", "plan.approved");
stop();
await delay(430);
assert(visits === 2, "unmounted page did not cancel refresh");

let releaseOld!: (value: Response) => void;
const late = new Promise<Response>(resolve => { releaseOld = resolve; });
try {
  const url = "/api/projects/p/operator/inbox";
  globalThis.fetch = () => late;
  const previous = cachedGetJson(url);
  clearGetCache("/api/projects/p");
  releaseOld(new Response("{}", { headers: { "X-ZF-Cursor": "old" } }));
  await previous;
  let requested = false;
  globalThis.fetch = async (_url, init) => {
    requested = true;
    assert(!new Headers(init?.headers).has("X-ZF-After"), "access changes must discard late cursors");
    return new Response("{}");
  };
  await cachedGetJson(url);
  assert(requested, "late result repopulated an invalidated query");
} finally { clearGetCache(); globalThis.fetch = saved; }
