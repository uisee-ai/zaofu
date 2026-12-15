import { test, expect } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({viewport: {width: 1440, height: 960}, locale: "en-US"});

test("team approvals survive refresh and only the current delivery can be accepted", async ({page}) => {
  const {errors} = await installUiFixture(page);
  const address = "/?project=ui-review&page=chat";
  const pending = {
    interaction_id:"edit-file", turn_id:"one", revision:3, request_digest:"sha256:edit",
    kind:"tool_approval", status:"pending", currentness:{attempt_id:"attempt"},
    request:{origin:"provider_tool", backend:"codex-headless", tool:"apply_patch", session_available:false,
      input:{changes:[{kind:{type:"update"},path:"board.js",diff:"-reset\n+resetAll"}]}},
  };
  const first = {turn_id:"one", state:"waiting_input", message:"Update reset", answer:"", active:true,
    created:"2026-12-14T01:00:00Z", interactions:[pending]};
  const second = {turn_id:"two", state:"completed", message:"Finish", answer:"Reviewed", active:false,
    created:"2026-12-14T01:02:00Z", changed_files:1, interactions:[{...pending,interaction_id:"allowed",status:"answered",response:{decision:"allow_once"}}], acceptance:undefined as undefined | {id:string; at:string}};
  let drift = true;
  let submitted = false;
  const team = () => ({members:[{id:"worker", name:"Lin", backend:"codex-headless", branch:"feat/board",
    role:"develop", checkout_id:"feature", turns:submitted ? [first,second] : [first]}]});
  await page.route("**/main-bot/overview*", route=>route.fulfill({json:{
    default_thread_id:"parent", project_id:"ui-review", conversation_id:"kanban-agent:ui-review",
    threads:[{thread_id:"parent", title:"Orders", has_team:true, bucket:"active"}], counts:{}, child_activities:[],
  }}));
  await page.route("**/main-bot/threads/parent/team**", async route=>{
    const request = route.request();
    if(request.method()==="POST"){
      expect(request.postDataJSON()).toMatchObject({action:"accept",member:"worker",previous:"two",version:"tree-two"});
      second.acceptance = {id:"decision-2",at:"2026-12-14T01:03:00Z"};
      return route.fulfill({json:{ok:true}});
    }
    const id = new URL(request.url()).searchParams.get("turn_id");
    if(!id)return route.fulfill({json:team()});
    return route.fulfill({json:{version:"tree-"+id, target_tree:"target", target_head:"head", files:[], tests:[], checks:[],
      ...(id==="two" ? {stale:drift,drift:drift ? {total:1,paths:["outside.txt"],head_changed:false}:undefined,
        delivery:{phase:"ready",verified:!drift}} : {}),
      latest:id==="two", can_review:id==="two", can_accept:id==="two",
      rows:[{kind:"add",text:"+Version "+id,file:"board.js"}]}});
  });
  await page.route("**/webchat/interactions/edit-file/answer", async route=>{
    expect(route.request().postDataJSON()).toMatchObject({request_digest:"sha256:edit",revision:3,
      currentness:{attempt_id:"attempt"},response:{decision:"allow_once"}});
    first.active=false;
    first.state="completed";
    pending.status="answered";
    submitted=true;
    await route.fulfill({json:{consumed:true,resume:{status:"delivered_to_provider"}}});
  });
  await page.goto(address);
  const card=page.getByTestId("mb-approval-card-edit-file");
  await expect(card).toContainText("Lin");
  await page.reload();
  await expect(card).toContainText("resetAll");
  await expect(page.getByTestId("team-summary")).toContainText("Lin");
  await expect(page.getByTestId("mb-start-project")).toHaveCount(0);
  await page.getByTestId("team-open").click();
  await expect(page.getByTestId("team-panel")).toContainText("1 pending");
  await card.getByTestId("mb-approve-once-btn").click();
  await expect(card).toHaveCount(0);
  await page.getByTestId("open-walkthrough").click();
  const dialog=page.getByTestId("walkthrough");
  await dialog.getByRole("button",{name:"v1",exact:true}).click();
  await expect(dialog).toContainText("Version one");
  await expect(page.getByTestId("walk-accept")).toHaveCount(0);
  await dialog.getByText("View latest").click();
  await expect(dialog.getByTestId("walk-replay")).not.toContainText("ready");
  await expect(dialog.getByTestId("walk-drift")).toContainText("outside.txt");
  await expect(dialog.getByTestId("walk-accept")).toHaveCount(0);
  drift=false;
  await dialog.getByTestId("walk-recheck").click();
  await expect(dialog.getByTestId("walk-replay")).toContainText("Independent replay passed");
  await page.getByTestId("walk-accept").click();
  await expect(dialog).toContainText("decision-2");
  await page.reload();
  await expect(page.getByTestId("team-summary")).toContainText("Accepted");
  await expect(page.getByTestId("team-summary")).toContainText("Approved · Net file changes: 1");
  expect(errors).toEqual([]);
});
