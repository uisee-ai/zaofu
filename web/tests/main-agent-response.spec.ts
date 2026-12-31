import { createHash } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ locale: "en-US" });

async function conversation(page: Page, state: string, handedOff = false, plain = false, answer = "Discounts are correct.", beforeOpen?: () => Promise<void>) {
  const fixture = await installUiFixture(page);
  const thread = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "orders" };
  let parts: object[] | undefined;
  const started = Date.now() - 12_000;
  const iso = (offset: number) => new Date(started + offset).toISOString();
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    ...thread, default_thread_id: thread.thread_id, counts: {},
    threads: handedOff ? [{ ...thread, l1_read_only_lock: { read_only: true, task_id: "FEAT-1" } }] : [],
    child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/threads/orders/checkpoints", route => route.fulfill({ json: {
    checkpoints: [{ ...thread, message_id: "question", turn_id: "current", checkpoint_id: "before" }],
  } }));
  await page.route("**/main-bot/turns/current/diagnostics", route => route.fulfill({ json: {
    turn_id: "current", tokens_in: 12, tokens_out: 0, token_scope: "last_request",
  } }));
  await page.route("**/webchat/runtime?**", route => {
    const finished = ["completed", "cancelled", "failed"].includes(state);
    return route.fulfill({ json: {
      ...thread, capabilities: {}, interactions: [], queue: [], threads: [], artifacts: [],
      turns: [{ ...thread, turn_id: "current", state, permission_profile: "project_writer", backend: "codex-headless", request: { payload: { model: "example-model" } },
        created_at: iso(-4000), updated_at: iso(8000), started_at: iso(0), ended_at: finished ? iso(8000) : undefined,
        terminal_reason: state === "failed" ? "Check failed" : "" }],
      messages: [
        { role: "user", message_id: "question", created_at: iso(-4000), content: "Check order discounts" },
        ...(state === "completed" ? [{ role: "assistant", message_id: "answer", attachment_refs: [{turn_id: "current"}],
          content: answer, created_at: iso(8000) }] : []),
      ],
      context_dividers: plain ? [
        { id: "handoff", kind: "handoff", message_id: "question", sources: ["claude-headless"], target: "codex-headless" },
      ] : [],
      turn_parts: { current: parts ?? (plain ? [] : [
        {kind: "tool", state: "committed", refs: { tool_name: "Read", file_path: "cart.ts" }},
        {kind: "tool", state: "committed", refs: { tool_name: "Shell", command: "/bin/zsh -lc 'npm test'", tool_call_id: "test" }},
        ...(finished ? [{ kind: "tool_result", preview: "Checked cart totals", refs: { tool_call_id: "test" } }] : []),
      ]) },
    } });
  });
  await beforeOpen?.();
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByTestId("mb-turn-user")).toHaveCount(1);
  return { ...fixture, iso, update(next: string, steps?: object[]) { state = next; parts = steps; } };
}

test("in-flight access changes require one explicit follow-up and survive no reload", async ({page}, info) => {
  const {writes, update} = await conversation(page, "running");
  const shield = page.getByTestId("mb-permission-trigger");
  await shield.click();
  await page.getByRole("dialog", {name:"Permissions"}).getByRole("button", {name:"Full Access"}).click();
  await expect(page.getByText("This turn still uses Ask. Next message uses Full Access.")).toBeVisible();
  await page.screenshot({path:info.outputPath("access.png")});
  const sent = () => writes.filter(w => w.path.endsWith("/chat-orchestrator"));
  update("completed");
  const more = page.getByRole("button", {name:"Continue previous task with Full Access"});
  await expect(more).toBeEnabled();
  expect(sent()).toHaveLength(0);
  await more.click();
  await expect.poll(() => sent().length).toBe(1);
  expect(sent()[0].body.payload).toMatchObject({permission_profile:"workspace_writer",
    message:expect.stringContaining("previous request")});
  await expect(more).toHaveCount(0);
  await page.reload();
  await expect(shield).toHaveAccessibleName("Permissions · Ask");
  expect(sent()).toHaveLength(1);
});

test("cancelled run clears a pending permission increase", async ({page}) => {
  const {update} = await conversation(page, "running");
  const shield = page.getByTestId("mb-permission-trigger");
  await shield.click();
  await page.getByRole("dialog", {name:"Permissions"}).getByRole("button", {name:"Full Access"}).click();
  await expect(shield).toHaveAccessibleName("Permissions · Full Access");
  update("cancelled");
  await expect(shield).toHaveAccessibleName("Permissions · Ask");
  await expect(page.getByText(/Continue previous task/)).toHaveCount(0);
});

test("inline HTML uses the panel viewport without rewriting CSS or resizing to its content", async ({page}) => {
  const html = [
    "<style>body{margin:0} main{margin:10vh auto;height:100vh}",
    "@media(max-width:600px){main{margin:5vh auto}}</style>",
    "<main>Papertrail</main><button onclick=\"this.textContent='Archived'\">Archive</button>",
  ].join("\n");
  const requests: unknown[] = [];
  await conversation(page, "completed", false, false, "```html\n" + html + "\n```", async () => {
    await page.route("**/main-bot/html-preview", route => {
      const body = route.request().postDataJSON();
      requests.push(body);
      if (body.viewport !== "fixed" || body.html !== html)
        return route.fulfill({status:400, json:{detail:"Preview blocked"}});
      return route.fulfill({json:{ok:true, html, csp:"default-src 'none'", sandbox:"allow-scripts"}});
    });
  });
  expect(requests).toHaveLength(0);
  await page.getByRole("button", {name:"Preview HTML",exact:true}).click();
  await expect.poll(() => requests).toEqual([{html, viewport:"fixed"}]);
  const pane = page.getByTestId("mb-pane-preview");
  const frame = pane.getByTestId("mb-html-preview-iframe");
  await expect(frame).toHaveAttribute("sandbox","allow-scripts");
  await expect(frame).toHaveAttribute("referrerpolicy","no-referrer");
  const app = pane.frameLocator("iframe");
  await expect(app.getByRole("main")).toHaveText("Papertrail");
  const size = () => frame.evaluate(el => el.clientHeight);
  const height = await size();
  const checkViewport = async () => {
    const layout = await app.getByRole("main").evaluate(el => ({
      height: el.getBoundingClientRect().height, margin: parseFloat(getComputedStyle(el).marginTop),
      ratio: matchMedia("(max-width:600px)").matches ? 0.05 : 0.1,
    }));
    expect(layout.height).toBeCloseTo(await size(), 0);
    expect(layout.margin).toBeCloseTo(layout.height * layout.ratio, 0);
  };
  await checkViewport();
  await app.getByRole("button", {name:"Archive"}).click();
  await expect(app.getByRole("button")).toHaveText("Archived");
  expect(await size()).toBe(height);
  await page.setViewportSize({width:1280, height:height+500});
  await expect.poll(size).not.toBe(height);
  await checkViewport();
  expect(requests).toHaveLength(1);

  await pane.getByRole("button", {name:"Source", exact:true}).click();
  await pane.getByRole("button", {name:"Preview", exact:true}).click();
  await expect(app.getByRole("button")).toHaveText("Archived");
  expect(requests).toHaveLength(1);
  await pane.getByRole("button", {name:"Source", exact:true}).click();
  await pane.getByRole("button", {name:"Edit copy"}).click();
  const source = pane.getByTestId("mb-html-preview-source");
  await expect(source).toHaveValue(html);
  await source.fill("<div>Rejected by server</div>");
  await pane.getByRole("button", {name:"Preview changes"}).click();
  await expect(pane.getByRole("alert")).toBeVisible();
  await expect(frame).toHaveCount(0);
  await expect(pane.getByText("sandbox=allow-scripts")).toHaveCount(0);
});

test("reply and change pill open the same version, scoped evidence and isolated page", async ({page},info) => {
  const content = '<style>body{height:100vh}</style><button onclick="this.innerText=42">Start</button>';
  const blob = createHash("sha1").update("blob "+Buffer.byteLength(content)+"\0"+content).digest("hex");
  let stale = false, reads = 0, dirty = false;
  const answer = "[Relative](index.html) · [Absolute](/workspace/studio/index.html) · [Outside](/workspace/no/index.html) · [External](https://example.com)";
  const {update} = await conversation(page, "running", false, false, answer, async () => {
    await page.route("**/main-bot/file?*", r => {
      reads++;
      return r.fulfill({json:{path:"index.html",content,truncated:false,preview_blobs:[blob]}});
    });
    await page.route("**/main-bot/html-preview", r => {
      expect(r.request().postDataJSON()).toMatchObject({html:content,viewport:"fixed"});
      return r.fulfill({json:{ok:true,csp:"default-src 'none'",html:content}});
    });
    await page.route("**/main-bot/threads/*/review?*", r => r.fulfill({json:{
      checkout_id:"primary",checkpoint_id:new URL(r.request().url()).searchParams.get("checkpoint_id") || "",
      head:"1234567",workspace_tree:"tree",target_tree:"tree",stale,rows:[],tests:[],checks:[
        {status:"passed",tree:"tree",head:"1234567",stale:false},{status:"failed",tree:"other",head:"1234567",stale:true}],
      turns:dirty ? [{turn_id:"current",checkpoint_id:"before",target_tree:"tree",target_head:"1234567",
        changes:{files:1,additions:8,deletions:0,preview_path:"index.html"}}] : [],
      files:dirty ? [{path:"index.html",preview_blob:blob,additions:8,deletions:0}] : [],
      additions:dirty ? 8 : 0,deletions:0,file_count:dirty ? 1 : 0,
    }}));
  });
  const diff = page.getByTestId("mb-header-diff-pill");
  await expect(diff).not.toHaveClass(/has-changes/);
  dirty = true;
  await expect(diff).toHaveClass(/has-changes/, {timeout:9000});
  update("completed");
  const reply = page.getByTestId("mb-turn-assistant");
  await expect(reply).toContainText("Script checks · 1/1 passed");
  await expect(reply).toContainText("Browser · manual check required");
  await expect(reply.getByRole("link", {name:"External"})).toHaveAttribute("href","https://example.com/");
  await reply.getByRole("button", {name:"Outside"}).click();
  expect(reads).toBe(0);
  await expect(reply.getByRole("alert")).toBeVisible();
  for (const name of ["Relative","Absolute","Preview index.html"]) {
    await reply.getByRole("button", {name, exact:true}).click();
    const dialog = page.getByTestId("mb-file-reader");
    await expect(dialog.locator("iframe")).toHaveAttribute("sandbox","allow-scripts");
    const play = dialog.frameLocator("iframe").getByRole("button");
    // Wait for the new sandbox to paint its button before sending one real click.
    await expect(play).toBeInViewport();
    await play.hover();
    await play.click();
    await expect(play).toHaveText("42");
    await dialog.getByRole("button",{name:"Source",exact:true}).click();
    await expect(dialog.locator("code")).toHaveText(content);
    await dialog.getByRole("button",{name:"Preview",exact:true}).click();
    await expect(play).toHaveText("42");
    await page.screenshot({path:info.outputPath(name+".png")});
    await page.getByRole("button",{name:"Close index.html"}).click();
  }
  stale = true;
  await reply.getByRole("button",{name:"Relative"}).click();
  await expect(page.getByTestId("mb-file-reader").getByRole("alert")).toContainText("File changed");
  expect(reads).toBe(3);
});

test("a rendered link picks up its checkpoint when the review arrives later", async ({page}) => {
  let release!: () => void;
  const ready = new Promise<void>(resolve => { release = resolve; });
  await conversation(page,"completed",false,false,"完成。\n\n[试玩](index.html)\n\n- 已测",async () => {
    await page.route("**/main-bot/threads/*/review?*", async r => {
      await ready;
      await r.fulfill({json:{
        checkout_id:"primary",checkpoint_id:new URL(r.request().url()).searchParams.get("checkpoint_id")||"",
        workspace_tree:"tree",stale:false,rows:[],checks:[],tests:[],
        turns:[{turn_id:"current",checkpoint_id:"before",changes:{files:1,additions:2,deletions:0,preview_path:"index.html"}}],
        files:[{path:"index.html",preview_blob:"current"}],additions:2,deletions:0,file_count:1,
      }});
    });
    await page.route("**/main-bot/file?*", r => r.fulfill({json:{
      path:"index.html",content:"<p>Game</p>",truncated:false,preview_blobs:["current"]}}));
    await page.route("**/main-bot/html-preview", r => r.fulfill({json:{
      ok:true,csp:"default-src 'none'",html:"<p>Game</p>"}}));
  });
  const play = page.getByRole("button",{name:"试玩",exact:true});
  await expect(play).toBeVisible();
  release();
  await expect(page.getByTestId("mb-turn-changes")).toBeVisible();
  await play.click();
  await expect(page.getByTestId("mb-file-reader").frameLocator("iframe").getByText("Game")).toBeVisible();
});

test("live activity folds into a stable duration with tool details and preserves the final answer", async ({ page }, info) => {
  const { errors, update } = await conversation(page, "running");
  const toggle = page.getByTestId("mb-response-toggle");
  const reply = page.getByTestId("mb-turn-assistant");
  const clock = reply.getByRole("status");
  await expect(clock).toHaveText(/Working for \d+s/);
  const initial = await clock.innerText();
  await expect.poll(() => clock.innerText()).not.toBe(initial);
  const action = reply.getByRole("button", {name:"Running npm"});
  await expect(action).toBeVisible();
  await expect(toggle).toHaveCount(0);
  await expect(reply).not.toContainText(/zsh|npm test/);
  await expect(reply).toContainText("cart.ts");
  await expect(reply).not.toContainText("example-model");
  await page.screenshot({ path: info.outputPath("working.png") });
  await action.click();
  await expect(reply).toContainText("/bin/zsh -lc 'npm test'");
  await expect(reply).toContainText("cart.ts");
  update("completed");
  await expect(toggle).toHaveText(/Worked for\s*8s/);
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(toggle).toHaveAccessibleName("Worked for 8s");
  await expect(page.getByTestId("mb-response-latest")).toHaveCount(0);
  await expect(reply).toContainText("Discounts are correct.");
  await expect(reply).not.toContainText(/Generating|Checkpoint saved|files? touched|npm test|example-model/);
  await page.screenshot({ path: info.outputPath("completed.png") });
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(reply).not.toContainText(/example-model|New session|Session resumed|Handoff|tokens|characters/i);
  await expect(reply.getByTestId("mb-turn-usage")).toHaveCount(0);
  await expect(reply.getByTestId("mb-context-usage")).toHaveCount(0);
  await expect(reply.getByTestId("mb-part-card-shell")).toHaveCount(1);
  const shell = reply.getByTestId("mb-part-card-shell");
  await expect(shell.getByRole("button")).toHaveAccessibleName("Ran npm");
  await shell.getByRole("button").click();
  await expect(shell).toContainText("/bin/zsh -lc 'npm test'");
  await expect(reply).toContainText("Checked cart totals");
  await toggle.click();
  await expect(reply).not.toContainText("Checked cart totals");
  await expect(toggle).toHaveText(/Worked for\s*8s/);
  const edit = page.getByTitle("Edit from here");
  await edit.focus();
  await expect(edit.locator("..")).toHaveCSS("opacity", "1");
  expect(errors).toEqual([]);
});

test("live paragraphs separate command groups, return to thinking and fold after recovery", async ({page}, info) => {
  await page.setViewportSize({width:1280,height:890});
  const { update, iso, errors } = await conversation(page, "running", false, true);
  const activity = page.getByTestId("mb-response");
  const steps = page.getByTestId("mb-turn-parts-current");
  const thinking = activity.getByText("Thinking", {exact:true});
  await expect(thinking).toBeVisible();
  const note = (id: string, preview: string) => ({
    kind:"status", preview, refs:{commentary_id:id}, created_at:iso(2000),
  });
  const command = (id: string, command: string) => ({
    kind:"tool_use", refs:{tool_call_id:id, command, tool_name:"exec_command"}, state:"committed", created_at:iso(3000),
  });
  const result = (id: string, preview: string, tool_outcome = "completed") => ({
    kind:"tool_result", preview, refs:{tool_call_id:id, tool_outcome}, state:"committed", created_at:iso(5000),
  });
  const first = [
    {kind:"thinking", preview:"private note"}, {kind:"status", preview:"heartbeat"},
    note("intro","I’ll check how `cart.ts` handles "), note("intro","discounts before changing the calculation."),
    command("a","cat cart.ts"), result("a","Source loaded"), command("b","npm test"),
  ];
  update("running",first);
  const one = steps.getByTestId("mb-part-card-shell").first().getByRole("button");
  await expect(one).toHaveAccessibleName("Running npm · 2 commands");
  await expect(thinking).toHaveCount(0);
  await expect(steps.locator("code")).toHaveText("cart.ts");
  await one.click();
  await expect(steps).toContainText("Source loaded");
  const next = [...first, result("b","Expected 12, received 10","failed"),
    note("after","The discount was applied before rounding. I’ll run the corrected case against the full suite."),
    note("control",'::browser-complete{title="Checked test availability"}'),
    command("c",'/bin/zsh -lc "npm test -- --all'), result("c","24 passed")];
  update("running",next);
  await expect(steps.locator(".mb-progress-note")).toHaveCount(2);
  await expect(thinking).toBeVisible();
  await expect(one).toHaveAttribute("aria-expanded","true");
  await expect(steps).toContainText("Expected 12, received 10");
  const two = steps.getByRole("button",{name:"Ran npm"});
  await expect(two.locator("time")).toHaveAttribute("datetime",iso(5000));
  await two.click();
  await expect(steps).toContainText("24 passed");
  await one.click();
  await expect(steps).not.toContainText("Source loaded");
  await expect(steps).toContainText("24 passed");
  await two.click();
  await expect(steps).not.toContainText(/private note|heartbeat|exec_command|browser-complete/);
  await expect(steps.locator(":scope > *")).toHaveText([
    /cart.ts handles discounts/, /Ran 2 commands.*1 failed/, /rounding/, /Ran npm/,
  ]);
  await page.mouse.move(0,0);
  await page.screenshot({path:info.outputPath("timeline-live.png"),animations:"disabled"});
  update("running",[...next,{kind:"text", preview:"Discounts are"}]);
  await expect(page.getByTestId("mb-turn-assistant")).toContainText("Discounts are");
  await expect(thinking).toHaveCount(0);
  update("completed",next);
  const header = activity.getByRole("button",{name:"Worked for 8s"});
  await expect(header).toHaveAttribute("aria-expanded","false");
  await expect(activity).not.toContainText(/failed|commands|rounding/);
  await page.screenshot({path:info.outputPath("timeline-folded.png"),animations:"disabled"});
  await header.click();
  await expect(activity).toContainText("3 commands · 1 action failed");
  await one.click();
  await expect(steps).toContainText("Expected 12, received 10");
  await expect(steps).not.toContainText("24 passed");
  await page.mouse.move(0,0);
  await page.screenshot({path:info.outputPath("timeline-details.png"),animations:"disabled"});
  await page.reload();
  await expect(header).toHaveAttribute("aria-expanded","false");
  await header.click();
  await expect(steps.locator(".mb-progress-note")).toHaveCount(2);
  await expect(steps.getByTestId("mb-part-card-shell")).toHaveCount(2);
  expect(errors).toEqual([]);
});

test("a long quiet interval preserves the current phase without simulating a tool", async ({page}, info) => {
  await page.clock.install();
  const {update} = await conversation(page, "running",false,true);
  const latest = page.getByTestId("mb-response-latest");
  await expect(latest).toHaveText("Thinking");
  await page.clock.fastForward(25000);
  await expect(latest).toContainText(/ThinkingLast update \d+s ago/);
  await page.screenshot({path:info.outputPath("timeline-quiet.png"),animations:"disabled"});
  update("running",[{kind:"tool_use", state:"committed", refs:{command:"npm test", tool_call_id:"long"}}]);
  await expect(page.getByRole("button",{name:"Running npm"})).toBeVisible();
  await expect(latest).not.toContainText("Thinking");
  await expect(latest).toContainText("Last update");
  update("waiting_input");
  await expect(page.getByText("Waiting for your input")).toBeVisible();
  await expect(latest).toHaveCount(0);
});

test("narrow Chinese activity respects reduced motion, reading position and jump to latest", async ({page},info) => {
  await page.setViewportSize({width:390,height:844});
  await page.emulateMedia({reducedMotion:"reduce"});
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({language:"zh-CN"})));
  const {update, iso, errors} = await conversation(page, "running",false,true);
  const timeline = page.getByTestId("mb-timeline");
  const latest = page.getByTestId("mb-response-latest");
  const steps = page.getByTestId("mb-turn-parts-current");
  const gap = () => timeline.evaluate(el => el.scrollHeight - el.clientHeight - el.scrollTop);
  await expect(latest).toHaveText("思考中");
  await expect(latest.locator("svg")).toHaveCSS("animation-name","none");
  const parts = [
    {kind:"status",preview:"先检查 `cart.ts` 里的优惠计算，再核对订单总价。", refs:{commentary_id:"intro"}},
    ...["a","b"].flatMap(id=>[
      {kind:"tool_use",state:"committed",refs:{tool_call_id:id,tool_name:"exec_command",command:"npm test"}},
      {kind:"tool_result",preview:"优惠计算通过\n".repeat(18),refs:{tool_call_id:id,tool_outcome:"completed"},created_at:iso(6000)},
    ]),
    {kind:"status",preview:"折扣计算已通过，再核对边界条件。",refs:{commentary_id:"check"}},
  ];
  update("running",parts);
  const group = steps.getByRole("button",{name:"已运行 2 条命令"});
  await expect(group).toBeVisible();
  await expect.poll(gap).toBeLessThan(3);
  await expect(steps.locator(".mb-progress-note")).toHaveCount(2);
  await page.screenshot({path:info.outputPath("timeline-zh.png")});
  const notes = Array.from({length:24},(_,i)=>({kind:"status",preview:"检查第 "+(i+1)+" 个边界条件。",refs:{commentary_id:"extra"+i}}));
  update("running",[...notes,...parts]);
  await expect(steps.locator(".mb-progress-note")).toHaveCount(26);
  await expect.poll(gap).toBeLessThan(3);
  const top = () => timeline.evaluate(el=>el.scrollTop);
  const before = await top();
  await group.click();
  await expect(steps.locator(".mb-part-body")).toHaveCount(2);
  await expect.poll(top).toBeCloseTo(before,0);
  const jump = page.getByTestId("mb-jump-latest-btn");
  await expect(jump).toBeVisible();
  await timeline.evaluate(el=>{el.scrollTop = 80;});
  await expect.poll(top).toBe(80);
  update("running",[...notes,...parts,{kind:"text",preview:"正在生成回复。\n".repeat(20)}]);
  await expect(latest).toHaveCount(0);
  await expect.poll(top).toBe(80);
  await jump.click();
  await expect.poll(gap).toBeLessThan(3);
  await expect(jump).toHaveCount(0);
  expect(await timeline.evaluate(el=>el.scrollWidth <= el.clientWidth+1)).toBeTruthy();
  expect(errors).toEqual([]);
});

for (const [state, label] of [["waiting_input", "Waiting for your input"], ["cancelled", "Stopped"], ["failed", "Failed"]]) {
  test(`narrow response preserves ${state} without presenting it as running`, async ({ page }, info) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const { errors } = await conversation(page, state);
    const response = page.getByTestId("mb-response");
    await expect(response).toContainText(label);
    await expect(response).not.toContainText(/Working|npm test/);
    if (state === "waiting_input") await expect(response).not.toContainText(/\d+s/);
    else await expect(response).toContainText("8s");
    if (state === "failed") {
      const diagnostics = page.getByTestId("mb-diagnostics-current");
      await expect(diagnostics).toContainText("Check failed");
      await page.getByTestId("mb-diagnostics-toggle-current").click();
      await expect(diagnostics).toContainText("Last request tokens");
      await expect(diagnostics).toContainText("12 in / 0 out");
      await diagnostics.getByRole("button", { name: "Add to draft" }).click();
      await expect(page.getByTestId("mb-composer-textarea")).toHaveValue("Check order discounts");
    }
    expect(await response.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBeTruthy();
    await page.screenshot({ path: info.outputPath(state + ".png") });
    expect(errors).toEqual([]);
  });
}

test("adding a failed question preserves unsent text and never submits a duplicate", async ({ page }) => {
  const { writes, errors } = await conversation(page, "failed");
  const box = page.getByTestId("mb-composer-textarea");
  const restore = page.getByTestId("mb-diagnostics-current").getByRole("button", { name: "Add to draft" });
  await box.fill("Members must get HTTP 403.");
  await restore.click();
  await expect(box).toHaveValue("Check order discounts\n\nMembers must get HTTP 403.");
  await restore.click();
  await expect(box).toHaveValue("Check order discounts\n\nMembers must get HTTP 403.");
  expect(writes.filter(w => w.path.endsWith("/chat-orchestrator"))).toHaveLength(0);
  expect(errors).toEqual([]);
});

test("a transferred failure offers inspection without actions that need the original composer", async ({ page }) => {
  await conversation(page, "failed", true);
  await expect(page.locator(".mb-handoff-notice a")).toHaveText("FEAT-1");
  await expect(page.getByTestId("mb-diagnostics-current")).toBeVisible();
  await expect(page.getByRole("button", { name: "Add to draft" })).toHaveCount(0);
  await expect(page.getByTitle("Reply quoting this turn")).toHaveCount(0);
  await expect(page.getByTitle("Edit from here")).toHaveCount(0);
  await expect(page.getByTitle("Fork thread from here")).toHaveCount(1);
});

test("plain replies omit work details and confirmed handoffs belong to the prompt", async ({ page }) => {
  const { errors } = await conversation(page, "completed", false, true);
  const answer = page.getByTestId("mb-turn-assistant");
  await expect(answer).toContainText("Discounts are correct.");
  await expect(answer.getByTestId("mb-response")).toHaveCount(0);
  await expect(page.getByTestId("mb-divider-handoff")).toContainText("Context handoff · Claude → Codex");
  await expect(answer).not.toContainText(/New session|Context handoff|Worked for/);
  expect(errors).toEqual([]);
});

test("file tabs follow anchors, restore reading position and quote text without sending", async ({page}, info) => {
  const code = Array.from({length:180}, (_, i) => "const score" + (i+1) + " = " + (i+1)).join("\n");
  const md = "# Night Watch\n\nKeep the beacon lit.\n\n[See score](game.ts#L42)";
  const answer = "[Open logic](game.ts#L42) · [Read notes](README.md) · [Elsewhere](misc.ts) · `game.ts#L72`";
  const {writes,errors} = await conversation(page,"completed",false,false,answer, async () => {
    await page.route("**/main-bot/files?*", r => r.fulfill({json:{items:[{path:"game.ts"},{path:"README.md"}]}}));
    await page.route("**/main-bot/file?*", r => {
      const path = new URL(r.request().url()).searchParams.get("path");
      return r.fulfill({json:{path,content:path==="README.md" ? md : code,truncated:false}});
    });
    await page.route("**/main-bot/threads/*/review?*", r => r.fulfill({json:{
      checkout_id:"primary",checkpoint_id:"",head:"1234567",workspace_tree:"tree",
      base_tree:"base",target_tree:"tree",tests:[],checks:[],turns:[],rows:[],files:[],file_count:0,
    }}));
  });
  const answerBox = page.getByTestId("mb-turn-assistant");
  const draft = page.getByTestId("mb-composer-textarea");
  const scope = page.getByTestId("mb-file-reader");
  const tabs = page.locator(".mb-file-tabs");
  await draft.fill("Please check");
  await answerBox.getByRole("button",{name:"Open logic"}).click();
  const current = scope.getByRole("button",{name:"Line 42",exact:true});
  await expect(current).toBeInViewport();
  await expect(current).toHaveAttribute("aria-pressed","true");
  await expect(scope.locator(".hljs-keyword").first()).toHaveText("const");
  await scope.getByRole("button",{name:"Line 43",exact:true}).click({modifiers:["Shift"]});
  await scope.getByRole("button",{name:"Quote selection"}).click();
  await expect(page.locator(".mb-chip-label")).toHaveText("game.ts#L42-L43");
  await expect(page.locator(".mb-chip-label")).toHaveAttribute("title", /score42.*\n> const score43/);
  await expect(draft).toHaveValue("Please check");
  await tabs.getByRole("button",{name:"game.ts",exact:true}).dblclick();
  await expect(scope.getByRole("button",{name:"Unpin tab"})).toBeVisible();
  const scroller = scope.locator(".mb-reader-content");
  await scroller.evaluate(node => node.scrollTop = 1900);
  await expect.poll(() => scroller.evaluate(node=>node.scrollTop)).toBeGreaterThan(1800);
  await answerBox.getByRole("button",{name:"Read notes"}).click();
  await expect(scope.getByRole("heading",{name:"Night Watch"})).toBeVisible();
  await scope.getByText("Keep the beacon lit.").selectText();
  await scope.getByRole("button",{name:"Quote selection"}).click();
  await expect(page.locator(".mb-chip-label").last()).toHaveAttribute("title", /Keep the beacon lit/);
  await page.screenshot({path:info.outputPath("markdown.png")});
  await tabs.getByRole("button",{name:"game.ts",exact:true}).click();
  await expect.poll(() => scroller.evaluate(node=>node.scrollTop)).toBeGreaterThan(1800);
  await tabs.getByRole("button",{name:"README.md",exact:true}).click();
  await scope.getByRole("button",{name:"See score"}).click();
  await expect(current).toBeInViewport();
  await expect(current).toHaveAttribute("aria-pressed","true");
  await page.screenshot({path:info.outputPath("source.png")});
  await answerBox.getByRole("button",{name:"game.ts#L72",exact:true}).click();
  const inline = scope.getByRole("button",{name:"Line 72",exact:true});
  await expect(inline).toHaveAttribute("aria-pressed","true");
  await expect(inline).toBeInViewport();
  await answerBox.getByRole("button",{name:"Elsewhere"}).click();
  await expect(tabs.getByText("README.md")).toHaveCount(0);
  await expect(tabs.getByText("game.ts")).toBeVisible();
  await page.getByRole("button",{name:"Expand preview"}).click();
  await expect(draft).not.toBeVisible();
  await page.keyboard.press("Escape");
  await expect(draft).toBeVisible();
  await page.getByRole("button",{name:"Browse files"}).click();
  await page.locator(".mb-file-open-btn").filter({hasText:"README.md"}).dblclick();
  await expect(scope.getByRole("button",{name:"Unpin tab"})).toBeVisible();
  await page.setViewportSize({width:390,height:790});
  await scope.getByRole("button",{name:"Source",exact:true}).click();
  await scope.getByRole("button",{name:"Line 3",exact:true}).click();
  await page.screenshot({path:info.outputPath("mobile.png")});
  await scope.getByRole("button",{name:"Quote selection"}).click();
  await expect(draft).toBeVisible();
  await expect(page.locator(".mb-chip-label").last()).toHaveText("README.md#L3");
  await expect(draft).toHaveValue("Please check");
  expect(writes.filter(w=>w.path.endsWith("/chat-orchestrator"))).toHaveLength(0);
  expect(errors).toEqual([]);
});

test("review file opens its actual before and after sources even after another edit", async ({page}, info) => {
  const file = "cart.ts";
  const before = "const price = 7", after = "const price = 8";
  let liveReads = 0;
  await conversation(page,"completed",false,false,"[Cart](cart.ts#L1)",async () => {
    await page.route("**/main-bot/file?*", r => {
      liveReads++;
      return r.fulfill({json:{path:file,content:"const price = 9",truncated:false}});
    });
    await page.route("**/main-bot/threads/*/review?*", r => {
      const params = new URL(r.request().url()).searchParams;
      const selected = params.get("checkpoint_id") || "";
      return r.fulfill({json:{
        checkout_id:"primary",checkpoint_id:selected,head:"main",workspace_tree:"newer",target_tree:"recorded",base_tree:"base",
        stale:!!selected,tests:[],checks:[],turns:[{turn_id:"current",checkpoint_id:"before",
          changes:{files:1,additions:1,deletions:1}}],files:[{path:file,additions:1,deletions:1}],
        rows:[{file,kind:"del",text:"-"+before,side:"old",lineNumber:1},
          {file,kind:"add",text:"+"+after,side:"new",lineNumber:1}],
        file_versions: params.get("file_path")===file && selected==="before" ?
          {path:file,before:{blob:"old",content:before},after:{blob:"new",content:after}} : undefined,
      }});
    });
  });
  const scope = page.getByTestId("mb-file-reader");
  await page.getByTestId("mb-turn-changes").click();
  await page.locator(".mb-diff-file-pill").filter({hasText:file}).click();
  await expect(scope.locator(".del code")).toHaveText("-"+before);
  await expect(scope.locator(".add code")).toHaveText("+"+after);
  await expect(scope).toContainText("Workspace changed");
  await page.screenshot({path:info.outputPath("diff.png")});
  await scope.getByRole("button",{name:"Before",exact:true}).click();
  await expect(scope.locator("code")).toHaveText(before);
  await scope.getByRole("button",{name:"After",exact:true}).click();
  await expect(scope.locator("code")).toHaveText(after);
  await page.getByTestId("mb-turn-assistant").getByRole("button",{name:"Cart",exact:true}).click();
  await expect(scope.locator("code")).toHaveText(after);
  expect(liveReads).toBe(0);
  await scope.getByRole("button",{name:"Preview latest version"}).click();
  await expect(scope.locator("code")).toHaveText("const price = 9");
  await scope.getByRole("button",{name:"View historical version"}).click();
  await expect(scope.locator("code")).toHaveText(after);
  expect(liveReads).toBe(1);
});

test("switching files ignores late results and offers no live download for a truncated page", async ({page}) => {
  let release!: () => void;
  const blocked = new Promise<void>(resolve=>{ release=resolve; });
  const answer = "[Slow](slow.ts) · [Notes](fast.md) · [Page](large.html)";
  let executions=0;
  await conversation(page,"completed",false,false,answer, async () => {
    await page.route("**/main-bot/threads/*/review?*", r=>r.fulfill({json:{
      checkout_id:"primary",checkpoint_id:"",workspace_tree:"main",base_tree:"base",target_tree:"main",
      turns:[],rows:[],tests:[],checks:[],files:[],
    }}));
    await page.route("**/main-bot/files?*", r=>r.fulfill({json:{items:[{path:"large.html"}]}}));
    await page.route("**/main-bot/html-preview", r=>{executions++;return r.abort()});
    await page.route("**/main-bot/file?*", async r=>{
      const path=new URL(r.request().url()).searchParams.get("path");
      if(path==="slow.ts") await blocked;
      return r.fulfill({json:{path,content:path==="fast.md"?"# New note":"not current",truncated:path==="large.html"}});
    });
  });
  const reply=page.getByTestId("mb-turn-assistant");
  const pending=page.waitForResponse(r=>r.url().includes("file?path=slow.ts"));
  const start=page.waitForRequest(r=>r.url().includes("file?path=slow.ts"));
  await reply.getByRole("button",{name:"Slow"}).click();
  await start;
  await reply.getByRole("button",{name:"Notes"}).click();
  const heading=page.getByRole("heading",{name:"New note"});
  await expect(heading).toBeVisible();
  release();
  await pending;
  await expect(heading).toBeVisible();
  await page.getByRole("button",{name:"Browse files"}).click();
  await page.getByTestId("mb-pane-files").getByTestId("mb-project-preview").click();
  const scope=page.getByTestId("mb-file-reader");
  await expect(scope.getByRole("alert")).toContainText("File changed");
  await expect(scope.locator("iframe")).toHaveCount(0);
  await expect(scope.getByRole("button",{name:"Download file"})).toHaveCount(0);
  expect(executions).toBe(0);
});

async function changedFile(page: Page, path: string, saved: string, live: string) {
  const blob = createHash("sha1").update("blob " + Buffer.byteLength(saved) + "\0" + saved).digest("hex");
  const state = { saved, live, path, checkout: "primary", truncated: false, reads: 0, renders: [] as string[] };
  await conversation(page, "completed", false, false, "[File](" + path + ")", async () => {
    await page.route("**/main-bot/file?*", route => {
      const params = new URL(route.request().url()).searchParams;
      expect(params.get("checkout_id")).toBe("primary");
      expect(params.get("path")).toBe(path);
      state.reads++;
      return route.fulfill({json:{path:state.path, content:state.live, truncated:state.truncated}});
    });
    await page.route("**/main-bot/html-preview", route => {
      const { html, viewport } = route.request().postDataJSON();
      expect(viewport).toBe("fixed");
      state.renders.push(html);
      return route.fulfill({json:{ok:true,csp:"default-src 'none'",html}});
    });
    await page.route("**/main-bot/threads/*/review?*", route => {
      const params = new URL(route.request().url()).searchParams;
      const selected = params.get("checkpoint_id") || "";
      return route.fulfill({json:{
        checkout_id:selected ? state.checkout : "primary",checkpoint_id:selected,workspace_tree:"now",
        target_tree:"saved",stale:!!selected,tests:[],checks:[],rows:[],
        turns:[{turn_id:"current",checkpoint_id:"before",changes:{files:1,additions:1,deletions:0,preview_path:path}}],
        files:[{path,preview_blob:blob,additions:1,deletions:0}],
        file_versions:params.has("file_path") ? {path,before:null,after:{blob,content:state.saved}} : undefined,
      }});
    });
  });
  const open = page.getByTestId("mb-turn-assistant").getByRole("button",{name:"Preview " + path,exact:true});
  const reader = page.getByTestId("mb-file-reader");
  const click = (name:string) => reader.getByRole("button",{name,exact:true}).click();
  return {state, open, reader, click};
}

test("changed HTML waits for a choice, reloads latest and isolates the verified history", async ({page}) => {
  const old = "<button>荷塘 1</button>", current = "<button>荷塘 2</button>";
  const {state,open,reader,click} = await changedFile(page,"pond.html",old,current);
  await open.click();
  await expect(reader.getByText("Choose a version")).toBeVisible();
  await expect(reader.locator("iframe")).toHaveCount(0);
  expect(state.reads).toBe(0);
  expect(state.renders).toEqual([]);
  const game = reader.frameLocator("iframe").getByRole("button");
  await click("Preview latest version");
  await expect(game).toHaveText("荷塘 2");
  state.live = "<button>荷塘 3</button>";
  await click("Refresh");
  await expect(game).toHaveText("荷塘 3");
  await click("View historical version");
  await expect(game).toHaveText("荷塘 1");
  await expect(reader.locator("iframe")).toHaveAttribute("sandbox","allow-scripts");
  expect(state.reads).toBe(2);
  expect(state.renders).toEqual([current,state.live,old]);
  await click("Source");
  await expect(reader.locator("code")).toHaveText(old);
  await click("Preview latest version");
  await expect(game).toHaveText("荷塘 3");
});

test("changed Markdown reads the selected document without running HTML", async ({page}) => {
  const {state,open,reader,click} = await changedFile(page,"guide.markdown","# Saved guide","# Live guide");
  await open.click();
  await expect(reader.getByText("Choose a version")).toBeVisible();
  await expect(reader.getByRole("button",{name:"Download file"})).toHaveCount(0);
  await click("View historical version");
  await expect(reader.getByRole("heading")).toHaveText("Saved guide");
  expect(state.reads).toBe(0);
  await click("Preview latest version");
  await expect(reader.getByRole("heading")).toHaveText("Live guide");
  await click("Source");
  await expect(reader.locator("code")).toHaveText("# Live guide");
  await click("View historical version");
  await expect(reader.getByRole("heading")).toHaveText("Saved guide");
  expect(state.reads).toBe(1);
  expect(state.renders).toEqual([]);
});

test("a version choice never renders corrupt history, a truncated or wrong path, or the wrong checkout", async ({page}) => {
  const {state,open,reader,click} = await changedFile(page,"pond.htm","<p>old</p>","<p>live</p>");
  await open.click();
  state.saved = "<p>other</p>";
  await click("View historical version");
  await expect(reader.getByRole("alert")).toContainText("unavailable");
  state.truncated = true;
  await click("Preview latest version");
  await expect(reader.getByRole("alert")).toContainText("incomplete");
  state.truncated = false;
  state.path = "other.htm";
  await click("Refresh");
  await expect(reader.getByRole("alert")).toBeVisible();
  state.checkout = "other";
  await open.click();
  await expect(reader.getByRole("alert")).toContainText("incomplete");
  await expect(reader.getByRole("button",{name:"Preview latest version"})).toHaveCount(0);
  await expect(reader.locator("iframe")).toHaveCount(0);
  expect(state.renders).toEqual([]);
});

test("an ignored output offers only the current build and waits for positive iframe dimensions", async ({page},info) => {
  const path = "dist/frog.html";
  const html = '<main>Loading</main><script>document.querySelector("main").textContent = innerWidth && innerHeight ? "Ready" : "Empty"</script>';
  let reads = 0;
  await conversation(page, "completed", false, false, "[Offline game]("+path+")", async () => {
    await page.route("**/main-bot/threads/*/review?*", route => {
      const q = new URL(route.request().url()).searchParams;
      return route.fulfill({json:{
        checkout_id:"primary",checkpoint_id:q.get("checkpoint_id")||"",workspace_tree:"live",target_tree:"recorded",
        current_output:q.get("file_path"),stale:true,files:[],rows:[],checks:[],tests:[],
        turns:[{turn_id:"current",checkpoint_id:"before",changes:{files:1,additions:1,deletions:0,preview_path:"index.html"}}],
      }});
    });
    await page.route("**/main-bot/file?*", route => {
      reads++;
      expect(new URL(route.request().url()).searchParams.get("path")).toBe(path);
      return route.fulfill({json:{path,content:html,truncated:false}});
    });
    await page.route("**/main-bot/html-preview", route => {
      expect(route.request().postDataJSON()).toMatchObject({html,viewport:"fixed"});
      return route.fulfill({json:{ok:true,csp:"default-src 'none'",html}});
    });
  });
  await expect(page.getByTestId("mb-turn-changes")).toBeVisible();
  const reader = page.getByTestId("mb-file-reader");
  await page.getByRole("button",{name:"Offline game",exact:true}).click();
  await expect(reader).toContainText("Current build only");
  expect(reads).toBe(0);
  await reader.getByRole("button",{name:"Preview latest version"}).click();
  await expect(reader.frameLocator("iframe").getByRole("main")).toHaveText("Ready");
  await expect(reader.getByRole("button",{name:"View historical version"})).toHaveCount(0);
  await expect(reader.locator("iframe")).toHaveAttribute("sandbox","allow-scripts");
  await expect(reader).toContainText("Historical version unavailable.");
  await page.screenshot({path:info.outputPath("standalone.png")});
});

test("inline dependencies are previewed while Source preserves the entry", async ({page}) => {
  const path = "index.html", source = '<script src="game.js"></script>';
  const html = '<script>document.body.innerHTML="ok"</script>';
  let renders = 0, broken = false;
  await conversation(page, "completed", false, false, "Game", async () => {
    await page.route("**/main-bot/threads/*/review?*", r=>r.fulfill({json:{
      checkout_id:"primary",checkpoint_id:"",workspace_tree:"main",base_tree:"base",target_tree:"main",
      turns:[],rows:[],tests:[],checks:[],files:[],
    }}));
    await page.route("**/main-bot/files?*",r=>r.fulfill({json:{items:[{path}]}}));
    await page.route("**/main-bot/file?*",r=>r.fulfill({json:{path,content:source,truncated:false,
      preview:broken ? {error:"assets"} : {html,entry:"dist/game.html"}}}));
    await page.route("**/main-bot/html-preview",r=>{
      renders++;
      expect(r.request().postDataJSON().html).toBe(html);
      return r.fulfill({json:{ok:true,csp:"default-src 'none'",html:"<main>ok</main>"}});
    });
  });
  await page.getByRole("button",{name:"Open context panel"}).click();
  await page.getByRole("tab",{name:"Files"}).click();
  await page.getByTestId("mb-pane-files").getByTestId("mb-project-preview").click();
  const reader=page.getByTestId("mb-file-reader");
  await expect(reader.frameLocator("iframe").getByRole("main")).toHaveText("ok");
  await expect(reader).toContainText("Standalone build · dist/game.html");
  await reader.getByRole("button",{name:"Source",exact:true}).click();
  await expect(reader.locator("code")).toHaveText(source);
  broken=true;
  await reader.getByRole("button",{name:"Refresh",exact:true}).click();
  await reader.getByRole("button",{name:"Preview",exact:true}).click();
  await expect(reader.getByRole("alert")).toContainText("local asset");
  expect(renders).toBe(1);
});

function twoPages() {
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Resources << >> >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Resources << >> >>",
  ];
  let pdf = "%PDF-1.4\n";
  const offsets = objects.map((obj,i)=>{
    const offset = pdf.length;
    pdf += (i+1)+" 0 obj\n"+obj+"\nendobj\n";
    return String(offset).padStart(10,"0")+" 00000 n \n";
  });
  const start = pdf.length;
  pdf += "xref\n0 5\n0000000000 65535 f \n"+offsets.join("")+
    "trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n"+start+"\n%%EOF\n";
  return "data:application/pdf;base64,"+Buffer.from(pdf).toString("base64");
}

test("image and PDF links use passive media views with zoom and pagination",async ({page})=>{
  const pixel = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
  await conversation(page,"completed",false,false,"[Art](frog.png) · [Guide](guide.pdf)",async ()=>{
    await page.route("**/main-bot/file?*",r=>{
      const path=new URL(r.request().url()).searchParams.get("path");
      return r.fulfill({json:{path,content:"",truncated:false,preview:{media:path==="frog.png"?pixel:twoPages()}}});
    });
    await page.route("**/main-bot/threads/*/review?*",r=>r.fulfill({json:{
      checkout_id:"primary",checkpoint_id:"",files:[],rows:[],checks:[],tests:[],turns:[],
    }}));
  });
  const reader=page.getByTestId("mb-file-reader");
  await page.getByRole("button",{name:"Art",exact:true}).click();
  await expect(reader.getByRole("img",{name:"frog.png"})).toBeVisible();
  await reader.getByRole("button",{name:"Zoom in"}).click();
  await expect(reader).toContainText("125%");
  await page.getByRole("button",{name:"Guide",exact:true}).click();
  await expect(reader.locator("canvas")).toHaveAttribute("height","600",{timeout:10000});
  await reader.getByRole("button",{name:"Next page"}).click();
  await expect(reader.locator("canvas")).toHaveAttribute("height","400");
  await expect(reader).toContainText("2 / 2");
  await expect(reader.locator("iframe, object, embed")).toHaveCount(0);
});

test("delivery cards keep raw files separate, compare validated copies and quote only on request", async ({ page, context }) => {
  const fence = "\x60\x60\x60";
  const raw = "<title>Papertrail</title>\n<h1>Files</h1>\n<p>" + fence + " sample</p>  ";
  const copy = raw.replace("Files", "Library");
  const requests: string[] = [];
  await conversation(page, "completed", false, false, [
    "Start of reply", fence + "html", raw, fence, "Between documents",
    fence + "svg", "<svg/>", fence, "End of reply", fence + "html", "incomplete",
  ].join("\n"), async () => {
    await page.route("**/main-bot/html-preview", route => {
      const {html} = route.request().postDataJSON();
      requests.push(html);
      return route.fulfill({json:{ok:true, html:"<!--isolated-->" + html, csp:"default-src 'none'", sandbox:"allow-scripts"}});
    });
  });
  await expect(page.getByTestId("mb-preview-html-btn")).toHaveCount(2);
  await expect(page.getByText("Between documents")).toBeVisible();
  await page.getByRole("button", {name:"View source", exact:true}).first().click();
  const pane = page.getByTestId("mb-pane-preview");
  const button = (name: string) => pane.getByRole("button", {name, exact:true});
  await expect(pane.locator(".mb-source-line")).toHaveCount(3);
  await expect(pane.locator(".hljs-name").first()).toBeVisible();
  expect(requests).toHaveLength(0);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await button("Copy source").click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(raw);
  const download = page.waitForEvent("download");
  await button("Download source").click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("index.html");
  expect((await import("node:fs")).readFileSync(await file.path(), "utf8")).toBe(raw);
  await button("Edit copy").click();
  await pane.getByRole("textbox").fill(copy);
  await button("Preview changes").click();
  await expect(pane.frameLocator("iframe").getByRole("heading")).toHaveText("Library");
  await button("Phone width · 390 px").click();
  await expect(pane.locator("iframe")).toHaveCSS("width","390px");
  await button("Expand panel").click();
  await expect(page.locator(".mb-center-column")).toBeHidden();
  await button("Restore panel").click();
  await button("Fit width").click();
  await button("Compare previews").click();
  await expect(pane.frameLocator("iframe").first().getByRole("heading")).toHaveText("Files");
  await expect(pane.frameLocator("iframe").last().getByRole("heading")).toHaveText("Library");
  expect(requests).toEqual([copy,raw]);
  await button("Changes").click();
  await expect(pane.locator(".mb-source-line.del")).toHaveText("2- <h1>Files</h1>");
  await expect(pane.locator(".mb-source-line.add")).toHaveText("2+ <h1>Library</h1>");
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("Review this");
  await button("Feedback").click();
  await expect(draft).toHaveValue("Review this");
  await expect(page.locator(".mb-chip-label")).toHaveAttribute("title", /v2[\s\S]*Library/);
  await expect(page.locator(".mb-chip-label")).not.toHaveAttribute("title", /answer#1/);
  await button("Source").click();
  await pane.getByLabel("Current version").selectOption("0");
  await button("Edit copy").click();
  await expect(pane.getByRole("textbox")).toHaveValue(raw);
  await button("Cancel").click();
  await page.getByRole("button",{name:"View source",exact:true}).last().click();
  await expect(button("Changes")).toHaveCount(0);
  await expect(pane.locator(".mb-source-line")).toContainText("<svg/>");
  await page.getByRole("button",{name:"View source",exact:true}).first().click();
  await expect(pane.getByLabel("Current version")).toHaveValue("0");
  expect(requests).toEqual([copy,raw]);
});

test("manual HTML starts inert and fails closed on an incomplete validation response", async ({ page }) => {
  await conversation(page, "completed", false, false, "No attachment", async () => {
    await page.route("**/main-bot/html-preview", route => route.fulfill({json:{ok:true, html:"<b>Invalid</b>"}}));
  });
  await page.getByTestId("mb-header-more-btn").click();
  await page.getByTestId("mb-menu-preview").click();
  const pane = page.getByTestId("mb-pane-preview");
  await pane.getByRole("textbox").fill("<h1>Manual</h1>");
  await expect(pane.locator("iframe")).toHaveCount(0);
  await pane.getByRole("button",{name:"Preview",exact:true}).click();
  await expect(pane.getByRole("alert")).toBeVisible();
  await expect(pane.getByRole("textbox")).toHaveValue("<h1>Manual</h1>");
  await expect(pane.locator("iframe")).toHaveCount(0);
});

test("worktree switch isolates copies and feedback and invalidates a late response", async ({page}) => {
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const original = "<h1>First</h1>";
  const fence = "\x60\x60\x60";
  const primary = { id: "primary", path: "/workspace/studio", name: "studio", branch: "main", head: "1234567" };
  const linked = { id: "linked", path: "/workspace/linked", name: "linked", branch: "feature", head: "7654321" };
  await conversation(page, "completed", false, false, fence + "html\n" + original + "\n" + fence, async () => {
    await page.route("**/main-bot/checkouts*", route => route.fulfill({json:{
      host:"test-host", default_id:"primary", worktrees:[primary,linked], branches:["main","feature"],
    }}));
    await page.route("**/main-bot/html-preview", async route => {
      const {html} = route.request().postDataJSON();
      if (html === original) await pending;
      return route.fulfill({json:{ok:true, html, csp:"default-src 'none'", sandbox:"allow-scripts"}});
    });
  });
  const tree = page.getByRole("combobox", {name:"Worktree"});
  await expect(tree).toHaveValue("primary");
  await page.getByRole("button", {name:"View source"}).click();
  const pane = page.getByTestId("mb-pane-preview");
  await pane.getByRole("button", {name:"Edit copy"}).click();
  await pane.getByRole("textbox").fill("<h1>Second</h1>");
  await pane.getByRole("button", {name:"Preview changes"}).click();
  await pane.getByRole("button", {name:"Feedback"}).click();
  await expect(page.locator(".mb-chip-label")).toContainText("v2");
  const late = page.waitForResponse("**/main-bot/html-preview");
  await pane.getByLabel("Current version").selectOption("0");
  await tree.selectOption("linked");
  await expect(page.locator(".mb-chip-label")).toHaveCount(0);
  release();
  await late;
  await expect(pane.locator("iframe")).toHaveCount(0);
  await page.getByRole("button", {name:"View source"}).click();
  await expect(pane.getByLabel("Current version")).toHaveCount(0);
  await expect(pane.locator("code")).toHaveText(original);
});

test("compact chat returns from mobile preview with a removable line quote", async ({page}) => {
  await page.setViewportSize({width:390,height:780});
  const answer = "File \x60sample.html\x60\n\n~~~html\n<h1>Small</h1>\n~~~";
  await conversation(page, "completed", false, false, answer, async () => {
    await page.route("**/main-bot/html-preview", r => r.fulfill({json:{
      ok:true, html:"<h1>Small</h1>", csp:"default-src 'none'", sandbox:"allow-scripts",
    }}));
  });
  await page.getByRole("button", {name:"Preview HTML"}).click();
  const pane = page.getByTestId("mb-pane-preview");
  await expect(pane.frameLocator("iframe").getByRole("heading")).toHaveText("Small");
  await expect(pane.getByRole("button",{name:"Feedback"})).toBeInViewport();
  await pane.getByRole("button",{name:"Source",exact:true}).click();
  await pane.getByRole("button",{name:"Line 1"}).click();
  await pane.getByRole("button",{name:"Quote selection"}).click();
  await expect(pane).toHaveCount(0);
  await expect(page.locator(".mb-chip-label")).toHaveText("sample.html · v1 · L1");
  await expect(page.getByTestId("mb-composer-textarea")).toBeFocused();
});
