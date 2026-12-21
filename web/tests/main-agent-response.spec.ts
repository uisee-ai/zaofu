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
    const dialog = page.getByRole("dialog",{name:"Sandboxed preview"});
    await expect(dialog.locator("iframe")).toHaveAttribute("sandbox","allow-scripts");
    const play = dialog.frameLocator("iframe").getByRole("button");
    // Wait for the new sandbox to paint its button before sending one real click.
    await expect(play).toBeInViewport();
    await play.hover();
    await play.click();
    await expect(play).toHaveText("42");
    await dialog.getByRole("button",{name:"Source"}).click();
    await expect(dialog.locator("pre")).toHaveText(content);
    await dialog.getByRole("button",{name:"Preview",exact:true}).click();
    await expect(play).toHaveText("42");
    await page.screenshot({path:info.outputPath(name+".png")});
    await dialog.getByRole("button",{name:"Close"}).click();
  }
  stale = true;
  await reply.getByRole("button",{name:"Relative"}).click();
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText("File changed");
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
  await expect(page.frameLocator("dialog iframe").getByText("Game")).toBeVisible();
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
