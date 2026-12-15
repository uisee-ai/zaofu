import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({viewport: {width: 1440, height: 960}, locale: "en-US"});

test("one frozen reply launches two candidates, retry stays on B and selection survives reload", async ({page}) => {
  const {errors} = await installUiFixture(page);
  const id = (key: string) => page.getByTestId(key);
  const thread = {project_id:"ui-review", conversation_id:"kanban-agent:ui-review", thread_id:"orders"};
  const source = {message_id:"reply", checkout_id:"primary", checkpoint_id:"frozen", head:"head", tree:"original"};
  const check = {command:"node --test ./test.mjs", path:"test.mjs", blob:"test-v1"};
  let started = false, retried = false, winner = "";
  const actions: string[] = [];
  await page.route("**/main-bot/overview*", r => r.fulfill({json:{
    ...thread, default_thread_id:"orders", threads:[{...thread,has_team:true,bucket:"active",title:"Orders"}],
    counts:{}, child_activities:[],
  }}));
  await page.route("**/webchat/runtime?**", r => r.fulfill({json:{
    ...thread, queue:[], threads:[], interactions:[], artifacts:[], turns:[{...thread,turn_id:"one", state:"completed"}],
    messages:[{role:"assistant", message_id:"reply", content:"Frozen reply", attachment_refs:[{turn_id:"one"}]}],
  }}));
  await page.route("**/main-bot/providers", r => r.fulfill({json:{providers:[
    {id:"codex-headless",available:true,reasons:{team:"",chat:"",browser:""}},
    {id:"antigravity-headless",available:false,reasons:{team:"login_required",chat:"login_required",browser:"login_required"}},
  ]}}));
  await page.route("**/main-bot/threads/orders/team**", async r => {
    const req = r.request();
    if (req.method() === "POST") {
      const body = req.postDataJSON();
      actions.push(body.action);
      if (body.action === "compare_preview") {
        expect(body.message_id).toEqual("reply");
        return r.fulfill({json:{source,tests:[check]}});
      }
      if (body.action === "compare_start") {
        expect(body).toMatchObject({source,test:check,A:"codex-headless",B:"codex-headless",message:"same task"});
        started = true;
      } else if (body.action === "compare_retry") {
        expect(body).toMatchObject({slot:"B",attempt:"B-1",group_id:"pair"});
        retried = true;
      } else if (body.action === "compare_select") {
        expect(body).toMatchObject({slot:"B",version:"v2",attempt:"B-2"});
        winner = "B";
      }
      return r.fulfill({json:{ok:true,group_id:"pair"}});
    }
    if (!req.url().includes("group_id")) {
      return r.fulfill({json:{members:[], groups:started ? [{id:"pair",winner}] : []}});
    }
    const delivery = {aligned:true,latest:true,selectable:true,rows:[],version:"v2",target_tree:"result",check:"uncovered"};
    const common = {history:[],backend:"codex-headless"};
    return r.fulfill({json:{id:"pair",winner,source:{...source,test:check},candidates:[
      {...common,slot:"A",attempt:"A-1",state:"completed",delivery},
      {...common,slot:"B",attempt:retried ? "B-2" : "B-1",state:retried ? "completed" : "start_failed",
        delivery:retried ? delivery : undefined},
    ]}});
  });
  await page.goto("/?project=ui-review&page=chat");
  await id("mb-turn-assistant").first().hover();
  let unintendedThreads = 0;
  page.on("request", req => {
    if (req.method() === "POST" && req.url().endsWith("/main-bot/threads")) unintendedThreads++;
  });
  await page.route("**/webchat/messages/reply/fork", r =>
    r.fulfill({status:409, json:{detail:"Fork boundary unavailable"}}));
  await page.getByTitle("Fork from this turn").click();
  await expect(page.getByText("Fork boundary unavailable", {exact:true})).toBeVisible();
  expect(unintendedThreads).toBe(0);
  await id("mb-turn-assistant").first().hover();
  await id("compare-reply").click();
  await expect(id("compare-dialog")).toContainText("original");
  await expect(id("compare-dialog").locator("select[name=B] option[value=antigravity-headless]")).toHaveJSProperty("disabled", true);
  await id("compare-message").fill("same task");
  await id("compare-start").click();
  await expect(id("retry-A")).toHaveCount(0);
  await id("retry-B").click();
  await expect(id("compare-dialog")).toContainText("identical files");
  await id("select-B").click();
  await expect(id("compare-continue")).toBeVisible();
  await page.reload();
  await id("compare-open").first().click();
  await expect(id("candidate-B")).toContainText("Selected");
  expect(actions).toEqual(["compare_preview","compare_start","compare_retry","compare_select"]);
  expect(errors).toEqual([]);
});
