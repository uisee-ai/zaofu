import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test("the checkout catalog and thread overview can load together before the first scoped history", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/main-bot/overview*", async route => {
    await held;
    await route.fallback();
  });
  const requests: URL[] = [];
  page.on("request", request => requests.push(new URL(request.url())));
  const reads = (suffix: string) => requests.filter(url => url.pathname.endsWith(suffix));
  await page.goto("/?project=ui-review&page=chat");
  try {
    await expect.poll(() => reads("/main-bot/overview").length).toBe(1);
    await expect.poll(() => reads("/main-bot/checkouts").length).toBe(1);
    expect(reads("/webchat/runtime")).toHaveLength(0);
  } finally {
    release();
  }
  await expect.poll(() => reads("/webchat/runtime").length).toBe(1);
  const scope = reads("/webchat/runtime")[0].searchParams;
  expect(scope.get("thread_id")).toBe("kanban:ui-review");
  expect(scope.get("checkout_id")).toBe("primary");
  expect(scope.get("include_context_dividers")).toBe("true");
  expect(reads("/main-bot/checkouts")).toHaveLength(1);
  expect(errors).toEqual([]);
});

test("restoring a chat reads only the selected runtime and loads tasks on demand", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  await page.addInitScript(() => {
    sessionStorage.setItem("zf.chat.thread.v1:ui-review", "saved");
    localStorage.setItem('zf.chat.checkout.v1:["ui-review","saved"]', "linked");
  });
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review",
    default_thread_id: "first", counts: {}, child_activities: [],
    threads: ["first", "saved"].map(thread_id => ({ thread_id, title: thread_id, bucket: "active" })),
  } }));
  await page.route("**/board-tasks", route => route.fulfill({ json: {
    project_id: "ui-review", tasks: [{ id: "UI-101", title: "Design a calmer workspace", status: "ready" }],
    archive_tasks: [],
  } }));
  const requests: URL[] = [];
  page.on("request", request => requests.push(new URL(request.url())));
  const reads = (suffix: string) => requests.filter(url => url.pathname.endsWith(suffix));
  for (const mode of ["open", "reload"]) {
    requests.length = 0;
    const ready = page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname.endsWith("/webchat/runtime") && url.searchParams.get("checkout_id") === "linked";
    });
    if (mode === "open") await page.goto("/?project=ui-review&page=chat");
    else await page.reload();
    await ready;
    expect(reads("/webchat/runtime").map(url => url.searchParams.get("thread_id"))).toEqual(["saved"]);
    expect(reads("/main-bot/checkouts")).toHaveLength(1);
    expect(reads("/snapshot/light")).toHaveLength(0);
    expect(reads("/board-tasks")).toHaveLength(0);
    const draft = page.getByTestId("mb-composer-textarea");
    await draft.fill("#UI-101");
    await expect(page.getByText("Design a calmer workspace", { exact: false }).first()).toBeVisible();
    await draft.fill("");
  }
  expect(errors).toEqual([]);
});

test("an archived saved chat falls back to the default and does not wait for background feeds", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  await page.addInitScript(() => sessionStorage.setItem("zf.chat.thread.v1:ui-review", "archived"));
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "first",
    counts: {}, child_activities: [], threads: [
      { thread_id: "first", title: "Open", bucket: "active" },
      { thread_id: "archived", title: "Closed", archived: true, bucket: "archived" },
    ],
  } }));
  const threads: string[] = [];
  const background: string[] = [];
  let release!: () => void;
  const history = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/webchat/runtime?*", async route => {
    threads.push(new URL(route.request().url()).searchParams.get("thread_id")!);
    await history;
    await route.fallback();
  });
  page.on("request", request => {
    const name = new URL(request.url()).pathname.split("/").at(-1)!;
    if (["deliveries", "workflow-requests", "prd", "inbox"].includes(name)) background.push(name);
  });
  await page.goto("/?project=ui-review&page=chat");
  try {
    await expect.poll(() => threads).toEqual(["first"]);
    await expect(page.getByTestId("mb-composer-textarea")).toBeVisible();
    expect(background).toEqual([]);
  } finally {
    release();
  }
  await expect.poll(() => [...background].sort()).toEqual(["deliveries", "inbox", "prd", "workflow-requests"]);
  expect(errors).toEqual([]);
});

test("a slow Swarm read survives intervening polls and the next poll still runs", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  const channel = { channel_id: "ch-search", name: "Search", status: "open", members: [], messages: [], seq: 1 };
  const member = { id: "dev", name: "Dev", role: "develop", checkout_id: "feature", branch: "feature",
    backend: "codex-headless", history: [{ turn_id: "one", state: "running", active: true }] };
  const swarm = { id: "bound", channel: channel.channel_id, parent: "parent", topic: "main", label: "QA",
    members: [member], archived: "" };
  await page.clock.install();
  await page.route("**/channels*", route => route.fulfill({ json: { channels: [channel] } }));
  await page.route("**/channels/ch-search**", route => route.fulfill({ json: channel }));
  let reads = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/main-bot/channel-teams?**", async route => {
    const request = ++reads;
    if (request === 2) await held;
    await route.fulfill({ json: { swarms: [{ ...swarm, members: request === 2
      ? [member, { ...member, id: "qa", name: "QA" }] : [member] }] } });
  });
  await page.goto("/?project=ui-review&page=channels&channel=ch-search&thread=main&preview=swarm&swarm=bound");
  const roster = page.getByTestId("swarm-member");
  await expect(roster).toHaveCount(1);
  await page.clock.fastForward(1700);
  try {
    await expect.poll(() => reads).toBe(2);
    await page.clock.fastForward(3400);
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    expect(reads).toBe(2);
  } finally {
    release();
  }
  await expect(roster).toHaveCount(2);
  await page.clock.fastForward(1700);
  await expect(roster).toHaveCount(1);
  expect(reads).toBe(3);
  expect(errors).toEqual([]);
});

test("a failed overview retries the saved conversation without opening a different chat", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  await page.addInitScript(() => sessionStorage.setItem("zf.chat.thread.v1:ui-review", "saved"));
  let catalogs = 0;
  await page.route("**/main-bot/checkouts*", route => {
    if (++catalogs > 1) return route.fallback();
    return route.fulfill({ json: { host: "test-host", default_id: "retired", branches: [], worktrees: [
      { id: "retired", path: "/workspace/old", name: "old", branch: "main", head: "abcdef0" },
    ] } });
  });
  let attempts = 0;
  await page.route("**/main-bot/overview*", route => {
    attempts++;
    return attempts === 1 ? route.fulfill({ status: 503, json: {} }) : route.fulfill({ json: {
      project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "first",
      threads: ["first", "saved"].map(thread_id => ({ thread_id, title: thread_id, bucket: "active" })),
      counts: {}, child_activities: [],
    } });
  });
  const history: string[] = [];
  page.on("request", request => {
    const url = new URL(request.url());
    if (url.pathname.endsWith("/webchat/runtime")) {
      history.push([url.searchParams.get("thread_id"), url.searchParams.get("checkout_id")].join("/"));
    }
  });
  await page.goto("/?project=ui-review&page=chat");
  const retry = page.getByRole("button", { name: "Retry connection" });
  await expect(retry).toBeVisible();
  expect(history).toEqual([]);
  await retry.click();
  await expect.poll(() => history).toEqual(["saved/primary"]);
  expect(catalogs).toBe(2);
  expect(errors).toEqual([]);
});

test("a slow active turn poll can finish even when another interval elapses", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  const scope = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "kanban:ui-review" };
  let requests = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.clock.install();
  await page.route("**/webchat/runtime?**", async route => {
    const ticket = ++requests;
    if (ticket === 2) await held;
    await route.fulfill({ json: {
      ...scope, capabilities: { native_steer: true }, queue: [], interactions: [], messages: [], context_dividers: [],
      turns: ticket === 1 ? [{ ...scope, turn_id: "current", current_attempt_id: "attempt", state: "running",
        backend: "codex-headless", permission_profile: "project_writer", request: { payload: { checkout_id: "primary" } } }] : [],
    } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const stop = page.getByTestId("mb-stop-btn");
  await expect(stop).toBeVisible();
  await page.clock.fastForward(1900);
  try {
    await expect.poll(() => requests).toBe(2);
    await page.clock.fastForward(3800);
    await expect(stop).toBeVisible();
    expect(requests).toEqual(2);
  } finally {
    release();
  }
  await expect(stop).toHaveCount(0);
  expect(requests).toBe(2);
  expect(errors).toEqual([]);
});
