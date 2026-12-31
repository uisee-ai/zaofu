import assert from "node:assert/strict";
import { serialRefresh } from "../src/app/serialRefresh.js";
import { notifyStreamResume, onStreamResume } from "../src/app/projectStreamResume.js";

let reads = 0;
let finish!: () => void;
const pending = new Promise<void>(resolve => { finish = resolve; });
const feed = serialRefresh(async () => {
  if (++reads === 1) {
    await pending;
    throw new Error("first read interrupted");
  }
});
const initial = feed.refresh();
assert.equal(feed.poll(), initial);
const queued = feed.refresh();
assert.equal(feed.refresh(), queued);
assert.equal(feed.poll(), queued);
assert.equal(reads, 1);
finish();
await assert.rejects(initial, /interrupted/);
await queued;
assert.equal(reads, 2);
await feed.poll();
assert.equal(reads, 3);

const updates: boolean[] = [];
const close = onStreamResume("active", gap => updates.push(gap));
notifyStreamResume("other");
notifyStreamResume("active");
notifyStreamResume("active", true);
close();
notifyStreamResume("active");
assert.deepEqual(updates, [false, true]);
console.log("serialRefresh tests passed");
