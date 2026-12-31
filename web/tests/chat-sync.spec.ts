import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

const channelUrl = "/?project=ui-review&page=channels&channel=ch-sample&thread=main";
const marker = (n: number) => `CHECK${String(n).padStart(5, "0")}`;

async function channelFixture(page: Page, size: number) {
  const { errors } = await installUiFixture(page);
  const members = ["lead", "arch", "qa"].map(member_id => ({
    member_id, member_type: "agent", role: member_id, display_name: member_id, status: "active",
  }));
  const channel = { channel_id: "ch-sample", name: "QA", status: "open", members, leader_member_id: "lead",
    discussion: { mode: "multi_lens", default_responder_id: "lead" } };
  const calls: number[] = [];
  let total = size;
  let delay = 0;
  let pending = 0;
  let peak = 0;
  await page.route("**/channels*", route => route.fulfill({ json: { channels: [channel] } }));
  await page.route("**/channels/ch-sample/conversation?**", async route => {
    const query = new URL(route.request().url()).searchParams;
    const before = query.get("before");
    const end = before ? Number(before.slice(1)) - 1 : total;
    const limit = Number(query.get("limit"));
    const start = Math.max(0, end - limit);
    calls.push(end);
    const messages = Array.from({ length: end - start }, (_, index) => {
      const n = start + index + 1;
      return { message_id: "m" + n, thread_id: "main", role: "user", member_id: "operator",
        text: marker(n), ts: new Date(Date.UTC(2026, 11, 28, 0, 0, n)).toISOString() };
    });
    const json = { ...channel, seq: total, messages, has_more: start > 0,
      next_before: start ? messages[0].message_id : "", page: { limit, returned: messages.length } };
    peak = Math.max(peak, ++pending);
    if (delay) await new Promise(resolve => setTimeout(resolve, delay));
    pending--;
    return route.fulfill({ json });
  });
  await page.goto(channelUrl);
  await expect(page.getByText(marker(size), { exact: true })).toBeAttached();
  const earlier = page.getByTestId("channel-load-earlier");
  return {
    calls, earlier, errors,
    slow: (ms: number) => { delay = ms; },
    peak: () => peak,
    add: async (count: number, notify = true) => {
      total += count;
      if (notify) {
        await page.evaluate(({ count, total }) => {
          for (let seq = total - count + 1; seq <= total; seq++) {
            window.dispatchEvent(new CustomEvent("fixture:sse", { detail: {
              type: "channel.message.posted", id: "e" + seq, seq,
              payload: { channel_id: "ch-sample", message_id: "m" + seq },
            } }));
          }
        }, { count, total });
      }
    },
  };
}

async function checkRange(page: Page, first: number, last: number) {
  await expect(page.getByText(marker(last), { exact: true })).toBeAttached();
  const more = page.getByRole("button", { name: /Show earlier completed turns/ });
  while (await more.count()) await more.click();
  const ids = await page.locator(".channel-timeline").evaluate(node =>
    Array.from((node.textContent || "").matchAll(/CHECK(\d+)/g), match => Number(match[1])));
  expect(ids).toEqual(Array.from({ length: last - first + 1 }, (_, i) => first + i));
}

test("idle chat refresh survives unrelated events following a reply", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  const messages = [{ role: "user", message_id: "first", content: "Start check" }];
  await page.route("**/webchat/runtime?**", route => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "kanban:ui-review",
    capabilities: {}, messages, turns: [], interactions: [], queue: [], threads: [], artifacts: [],
    turn_parts: {}, context_dividers: [],
  } }));
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.locator('[data-turn-anchor="first"]')).toHaveCount(1);
  messages.push({ role: "assistant", message_id: "second", content: "Saved new reply" });
  await page.evaluate(async () => {
    const send = (detail: unknown) => window.dispatchEvent(new CustomEvent("fixture:sse", { detail }));
    send({ seq: 2, id: "reply", type: "kanban.agent.reply", payload: { thread_id: "kanban:ui-review" } });
    await new Promise(resolve => setTimeout(resolve, 70));
    send({ seq: 3, id: "noise", type: "channel.message.posted", payload: { channel_id: "other" } });
  });
  await expect(page.locator('[data-turn-anchor="second"]')).toHaveCount(1);
  expect(errors).toEqual([]);
});

test("group chat bridges a disjoint page without dropping messages or the history cursor", async ({ page }) => {
  const fixture = await channelFixture(page, 59);
  await fixture.earlier.click();
  await expect(fixture.earlier).toHaveCount(0);
  await fixture.add(55);
  await checkRange(page, 1, 114);
  await expect(fixture.earlier).toHaveCount(0);
  expect(fixture.errors).toEqual([]);
});

test("an expanded group catches up 500 messages while preserving earlier pagination", async ({ page }) => {
  test.setTimeout(60_000);
  const fixture = await channelFixture(page, 10000);
  await fixture.earlier.click();
  await expect(page.getByText(marker(9901), { exact: true })).toBeAttached();
  await fixture.add(500);
  await checkRange(page, 9901, 10500);
  await fixture.earlier.click();
  await expect(page.getByRole("button", { name: /Show earlier completed turns/ })).toBeVisible();
  await checkRange(page, 9851, 10500);
  expect(fixture.calls.length).toBeLessThanOrEqual(10);
  expect(fixture.errors).toEqual([]);
});

test("a group reconciles silent updates on focus and online without overlapping reads", async ({ page }) => {
  const fixture = await channelFixture(page, 100);
  fixture.slow(360);
  await fixture.add(1, false);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect.poll(() => fixture.calls.length).toBe(2);
  await fixture.add(1, false);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(page.getByText(marker(102), { exact: true })).toBeAttached();
  expect(fixture.peak()).toBe(1);
  expect(fixture.errors).toEqual([]);
});

test("an explicit Swarm link reads the authorized roster while public history is slow", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  const channel = { channel_id: "ch-sample", name: "QA", members: [], messages: [], status: "open" };
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/channels*", r => r.fulfill({ json: { channels: [channel] } }));
  await page.route("**/channels/ch-sample/conversation?**", async r => {
    await held;
    await r.fulfill({ json: channel });
  });
  let teams = 0;
  await page.route("**/main-bot/channel-teams?**", r => {
    teams++;
    return r.fulfill({ json: { swarms: [] } });
  });
  await page.goto(channelUrl + "&preview=swarm");
  try {
    await expect.poll(() => teams, { timeout: 2200 }).toBe(1);
  } finally {
    release();
  }
  await expect(page.getByTestId("channel-private")).toBeVisible();
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect.poll(() => teams, { timeout: 2200 }).toBe(2);
  expect(errors).toEqual([]);
});

test("a restored connection reconciles both the idle chat and its team", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    default_thread_id: "parent", project_id: "ui-review", conversation_id: "kanban-agent:ui-review",
    threads: [{ thread_id: "parent", title: "Orders", has_team: true, bucket: "active" }],
    counts: {}, child_activities: [],
  } }));
  let teams = 0;
  let chats = 0;
  await page.route("**/main-bot/threads/parent/team", r => {
    teams++;
    return r.fulfill({ json: { members: [] } });
  });
  await page.route("**/webchat/runtime?**", r => {
    chats++;
    return r.fallback();
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect.poll(() => [chats, teams]).toEqual([1, 1]);
  await page.evaluate(() => {
    window.dispatchEvent(new Event("pagehide"));
    window.dispatchEvent(new Event("pageshow"));
  });
  await expect.poll(() => [chats, teams], { timeout: 3200 }).toEqual([2, 2]);
  expect(errors).toEqual([]);
});

test("stream gap recovery bridges the selected history even without a replayed post", async ({ page }) => {
  const fixture = await channelFixture(page, 59);
  await fixture.earlier.click();
  await expect(fixture.earlier).toHaveCount(0);
  await fixture.add(50, false);
  await page.evaluate(() => window.dispatchEvent(new CustomEvent("fixture:sse", {
    detail: { type: "stream.gap", seq: 109 },
  })));
  await checkRange(page, 1, 109);
  expect(fixture.calls).toEqual([59, 9, 109, 59]);
  expect(fixture.errors).toEqual([]);
});

test("an interrupted backfill retries without publishing a gap", async ({ page }) => {
  const fixture = await channelFixture(page, 59);
  await fixture.earlier.click();
  await expect(fixture.earlier).toHaveCount(0);
  let attempts = 0;
  await page.route("**/channels/ch-sample/conversation?**", async route => {
    if (new URL(route.request().url()).searchParams.has("before") && ++attempts === 1) {
      await route.fulfill({ status: 503, json: { detail: "connection interrupted" } });
    } else await route.fallback();
  });
  await fixture.add(55);
  await checkRange(page, 1, 114);
  expect(attempts).toBe(2);
  expect(fixture.errors).toEqual([]);
});
