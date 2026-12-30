import {expect, test, type Page} from "@playwright/test";
import {installUiFixture, openThreadSidebar} from "./ui-alignment.fixture";

test.use({ locale: "en-US" });

async function open(page: Page) {
  const {writes, errors} = await installUiFixture(page);
  const project = {project_id:"ui-review", conversation_id:"kanban-agent:ui-review"};
  const threads = ["orders", "second"].map(thread_id => ({
    ...project, thread_id, title:thread_id, turn_count:0, bucket:"active", latest_backend:"codex-headless",
  }));
  await page.route("**/main-bot/overview*", r => r.fulfill({json:{
    ...project, default_thread_id:"orders", thread_permissions:true, counts:{},threads,child_activities:[],git_hooks:{},
  }}));
  const saved = new Map<string,{tier:string; revision:string}>();
  const gate = {revoked:false, offline:false, reject:false, writes:0};
  await page.route("**/main-bot/threads/*/permission?*", async route => {
    const req = route.request();
    const key = req.url();
    const old = saved.get(key) ?? {tier:"ask",revision:"0"};
    if (gate.offline) return route.fulfill({status:503,json:{}});
    if (req.method() === "POST") {
      const {tier, revision} = req.postDataJSON();
      if (gate.reject || revision !== old.revision) return route.fulfill({status:409,json:{}});
      const next = {tier,revision:String(++gate.writes)};
      saved.set(key,next);
      return route.fulfill({json:{...next,revoked:false}});
    }
    const revoked = gate.revoked && old.tier === "full";
    return route.fulfill({json:{...old,tier:revoked ? "ask" : old.tier,revoked}});
  });
  await page.goto("/?project=ui-review&page=chat");
  const trigger = page.getByTestId("mb-permission-trigger");
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  const choose = async (name: string) => {
    await trigger.click();
    await page.getByRole("dialog",{name:"Permissions"}).getByRole("button",{name, exact:true}).click();
  };
  return {gate,trigger,choose,errors,sent:()=>writes.filter(w => w.path.endsWith("/chat-orchestrator"))};
}

test("managed permission survives reload and thread switches until explicitly downgraded", async ({page})=>{
  const {gate,trigger,choose,errors,sent} = await open(page);
  await choose("Full Access");
  await expect(trigger).toHaveAccessibleName("Permissions · Full Access");
  await page.reload();
  await expect(trigger).toHaveAccessibleName("Permissions · Full Access");
  await expect(page.getByTestId("mb-restore-access")).toHaveCount(0);
  await openThreadSidebar(page);
  await page.locator(".mb-thread-row").filter({hasText:"second"}).getByRole("button").first().click();
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  if (!await page.locator(".mb-thread-row").first().isVisible()) await openThreadSidebar(page);
  await page.locator(".mb-thread-row").filter({hasText:"orders"}).getByRole("button").first().click();
  await expect(trigger).toHaveAccessibleName("Permissions · Full Access");
  await page.getByTestId("agent-model-picker").click();
  await page.getByTestId("mb-permission-select").selectOption("ask");
  await expect.poll(()=>gate.writes).toBe(2);
  await page.reload();
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  expect(sent()).toHaveLength(0);
  expect(errors).toEqual([]);
});

test("revocation before send preserves the draft and clears the stale Full Access selection", async ({page})=>{
  const {gate,trigger,choose,sent} = await open(page);
  await choose("Full Access");
  await expect(trigger).toHaveAccessibleName("Permissions · Full Access");
  gate.revoked = true;
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("Keep this draft");
  await page.getByTestId("mb-send-btn").click();
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  await expect(draft).toHaveValue("Keep this draft");
  await expect.poll(()=>gate.writes).toBe(2);
  expect(sent()).toHaveLength(0);
  gate.revoked = false;
  await page.reload();
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
});

test("an unavailable check or a rejected save cannot dispatch with Full Access", async ({page})=>{
  const {gate,trigger,choose,sent} = await open(page);
  gate.reject = true;
  await choose("Full Access");
  await expect(page.getByText("Full Access could not be enabled. Using Ask.")).toBeVisible();
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  gate.reject = false;
  await choose("Full Access");
  await expect(trigger).toHaveAccessibleName("Permissions · Full Access");
  gate.offline = true;
  await page.evaluate(()=>window.dispatchEvent(new Event("focus")));
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  expect(sent()).toHaveLength(0);
});

test("managed permission checks the saved mode before sending and isolates each checkout", async ({page})=>{
  const {trigger,choose,sent} = await open(page);
  await choose("Full Access");
  await expect(trigger).toHaveAccessibleName("Permissions · Full Access");
  await page.evaluate(()=>localStorage.setItem('zf.chat.checkout.v1:["ui-review","orders"]',"linked"));
  await page.reload();
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  await expect(page.getByTestId("mb-composer-textarea")).toBeVisible();
  await page.evaluate(()=>localStorage.setItem('zf.chat.checkout.v1:["ui-review","orders"]',"primary"));
  await page.reload();
  await expect(trigger).toHaveAccessibleName("Permissions · Full Access");
  await page.getByTestId("mb-composer-textarea").fill("Verify after reopening");
  await page.getByTestId("mb-send-btn").click();
  await expect.poll(()=>sent().length).toBe(1);
  expect(sent()[0].body.payload).toMatchObject({permission_profile:"workspace_writer", thread_key:"orders"});
});
