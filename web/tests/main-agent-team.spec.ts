import { test, expect } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({viewport: {width: 1440, height: 960}, locale: "en-US"});

test("a single reviewer inherits the primary checkout and a writer needs a linked worktree", async ({page})=>{
  const {errors}=await installUiFixture(page);
  await page.route("**/main-bot/checkouts*",r=>r.fulfill({json:{host:"local",default_id:"primary",branches:["main"],
    worktrees:[{id:"primary",name:"main",branch:"main",path:"/sample",linked:false,head:"1234567"}]}}));
  await page.route("**/main-bot/providers",r=>r.fulfill({json:{providers:[
    {id:"codex-headless",available:true,reasons:{team:""}},
  ]}}));
  await page.goto("/?project=ui-review&page=chat");
  await page.getByTestId("mb-composer-textarea").fill("/assign Check undo");
  await page.getByTestId("mb-send-btn").click();
  const form=page.getByTestId("single-launch");
  const send=page.getByTestId("single-confirm");
  await expect(send).toBeEnabled();
  await expect(form.locator("summary")).toContainText("main");
  await form.getByLabel("Role").selectOption("develop");
  await expect(send).toBeDisabled();
  await expect(form.locator('[name="checkout"]')).toHaveCount(0);
  await expect(form.getByRole("alert")).toContainText("chat branch menu");
  await form.getByLabel("Role").selectOption("review");
  await expect(send).toBeEnabled();
  await expect(form.getByRole("alert")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("team approvals survive refresh and only the current delivery can be accepted", async ({page}) => {
  const {errors} = await installUiFixture(page);
  const address = "/?project=ui-review&page=chat";
  const pending = {
    interaction_id:"edit-file", turn_id:"one", revision:3, request_digest:"sha256:edit",
    kind:"tool_approval", status:"pending", currentness:{attempt_id:"attempt"},
    request:{origin:"provider_tool", backend:"codex-headless", tool:"apply_patch", session_allowed:true,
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
  let initialReads = 0;
  await page.route("**/main-bot/threads/parent/team**", async route=>{
    const request = route.request();
    if(request.method()==="POST"){
      expect(request.postDataJSON()).toMatchObject({action:"accept",member:"worker",previous:"two",version:"tree-two"});
      second.acceptance = {id:"decision-2",at:"2026-12-14T01:03:00Z"};
      return route.fulfill({json:{ok:true}});
    }
    initialReads++;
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
  expect(initialReads).toBe(1);
  await page.reload();
  await expect(card).toContainText("resetAll");
  await expect(card.getByTestId("tool-files").locator('[data-change="-"]')).toContainText("reset");
  await expect(card.getByTestId("tool-files").locator('[data-change="+"]')).toContainText("resetAll");
  await expect(card.getByTestId("mb-approve-session-btn")).toHaveCount(0);
  await card.getByTestId("tool-expand").click();
  const reader = page.getByRole("dialog", {name:"Edit board.js"});
  await expect(reader).toContainText("resetAll");
  await expect(reader.getByRole("button")).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(reader).toHaveCount(0);
  await expect(card.getByTestId("tool-expand")).toBeFocused();
  await card.getByTestId("mb-session-options").click();
  await expect(card.getByTestId("mb-approve-session-btn")).toBeVisible();
  await card.getByRole("button", {name:"Cancel"}).click();
  await card.getByTestId("mb-decline-open").click();
  await card.getByTestId("mb-decline-words-input").fill("Please revise");
  await page.keyboard.press("Enter");
  await expect(card.getByTestId("mb-decline-btn")).toBeVisible();
  await card.getByRole("button", {name:"Cancel"}).click();
  await expect(page.getByTestId("team-summary")).toContainText("Lin");
  await expect(page.getByTestId("mb-start-project")).toHaveCount(0);
  await expect(page.getByTestId("active-agents")).toHaveAccessibleName("1 pending");
  await page.getByTestId("active-agents").click();
  await expect(page.getByTestId("team-panel")).toContainText("1 pending");
  await page.getByRole("button",{name:/Show approval/}).click();
  await expect(card).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(card).toBeVisible();
  expect(submitted).toBe(false);
  await card.getByTestId("mb-approve-once-btn").click();
  await expect(card).toHaveCount(0);
  await expect(page.getByTestId("active-agents")).toHaveCount(0);
  await page.getByTestId("open-walkthrough").click();
  const dialog=page.getByTestId("walkthrough");
  await dialog.getByRole("button",{name:"v1",exact:true}).click();
  await expect(dialog).toContainText("Version one");
  await expect(page.getByTestId("walk-accept")).toHaveCount(0);
  await dialog.getByText("View latest").click();
  await expect(dialog.getByTestId("team-outcome")).toHaveText("Approved · Net file changes: 1");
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

test("schedule binds checkout and the message board only inserts an editable quote", async ({page})=>{
  const {errors} = await installUiFixture(page);
  const id=(key:string)=>page.getByTestId(key);
  const tree={id:"linked",name:"Orders",branch:"qa/orders",head:"abc123",linked:true};
  await page.route("**/main-bot/overview*",route=>route.fulfill({json:{
    default_thread_id:"parent",project_id:"ui-review",conversation_id:"kanban-agent:ui-review",
    threads:[{thread_id:"parent",title:"Orders",has_team:true,bucket:"active"}],counts:{},child_activities:[],
  }}));
  await page.route("**/main-bot/providers",route=>route.fulfill({json:{providers:[
    {id:"codex-headless",available:true,reasons:{chat:"",team:"",browser:""}},
  ]}}));
  await page.route("**/main-bot/checkouts*",route=>route.fulfill({json:{
    default_id:tree.id,host:"test-node",worktrees:[tree],branches:[tree.branch],
  }}));
  const members=["A","B"].map(name=>({id:name,name,role:"review",backend:"codex-headless",checkout_id:tree.id,
    branch:tree.branch,turns:[{turn_id:"turn-"+name,active:false,current_attempt_id:"attempt-"+name,
      created:"2026-12-15T01:00:00Z",interactions:[],state:"completed",answer:"Reply from "+name,message:"Check"}]}));
  const actions:Record<string,unknown>[]=[];
  let phase="";
  await page.route("**/main-bot/threads/parent/team",route=>{
    if(route.request().method()==="POST"){
      const body=route.request().postDataJSON();
      actions.push(body);
      phase=body.action==="agenda_create"?"pending":"cancelled";
      return route.fulfill({json:{ok:true}});
    }
    return route.fulfill({json:{members,agenda:phase?[{id:"planned",phase,kind:"timer",count:2,
      armed:true,runs:[],delay:15,message:"Check orders",checkout_id:tree.id,branch:tree.branch}]:[]}});
  });
  await page.goto("/?project=ui-review&page=chat");
  await id("mb-header-more-btn").click();
  await id("mb-menu-team").click();
  await id("team-more").click();
  await id("agenda-open").click();
  await id("agenda-interview").click();
  await id("agenda-message").fill("Clarify filters");
  await id("agenda-timer").click();
  await expect(id("agenda-message")).toHaveValue("");
  await id("agenda-delay").fill("15");
  await id("agenda-count").fill("2");
  await id("agenda-message").fill("Check orders");
  await id("agenda-submit").click();
  await expect(id("agenda-job")).toHaveAttribute("data-phase","pending");
  expect(actions[0]).toMatchObject({action:"agenda_create",kind:"timer",delay:15,count:2,confirmed:true,
    checkout_id:"linked",head:"abc123",backend:"codex-headless"});
  await id("agenda-cancel").click();
  await expect(id("agenda-job")).toHaveAttribute("data-phase","cancelled");
  expect(actions[1]).toMatchObject({id:"planned",checkout_id:"linked",action:"agenda_cancel"});
  await id("team-panel").getByRole("button",{name:"Activity",exact:true}).click();
  await id("feed-recipient").selectOption("B");
  await id("feed-forward").click();
  await expect(id("member-composer").locator("textarea")).toHaveValue(/turn-A.*\nReply from A/);
  expect(actions).toHaveLength(2);
  expect(errors).toEqual([]);
});

test("a plan or board entry opens the exact turn and drafts stay with each recipient", async ({page})=>{
  const {errors} = await installUiFixture(page);
  const id=(key:string)=>page.getByTestId(key);
  const members=["Lin","Yi","Xi","Su","Mo","An"].map((name,i)=>({
    id:name, name:name==="Mo"?"Interview · a74b5901":name, branch:"qa/"+name, checkout_id:"tree-"+name, backend:"codex-headless", role:"review",
    turns:[0,1].map(n=>({turn_id:name+n,state:"completed",active:false,created:`2026-12-15T01:0${i}:0${n}Z`,
      purpose:name==="Mo"?"interview":"", interactions:[],answer:name+" reply "+n,message:"Check "+name+" "+n})),
  }));
  const job={id:"planned",phase:"dispatched",kind:"timer",backend:"codex-headless",count:1,delay:15,
    message:"Check orders",branch:"qa/Lin",runs:[{turn:"Lin0",member:"Lin",at:1797296400}]};
  await page.route("**/main-bot/overview*",route=>route.fulfill({json:{
    default_thread_id:"parent",project_id:"ui-review",conversation_id:"kanban-agent:ui-review",
    threads:[{thread_id:"parent",title:"Orders",has_team:true,bucket:"active"}],counts:{},child_activities:[],
  }}));
  let writes=0;
  await page.route("**/main-bot/threads/parent/team",route=>{
    if(route.request().method()!=="GET") writes++;
    return route.fulfill({json:{members,agenda:[job]}});
  });
  await page.goto("/?project=ui-review&page=chat");
  const summary=id("team-summary");
  await expect(summary.locator("article")).toHaveCount(3);
  await summary.getByText("Show 3 more").click();
  await expect(summary.locator("article")).toHaveCount(6);
  await summary.getByText("Show less").click();
  await id("mb-header-more-btn").click();
  await id("mb-menu-team").click();
  const panel=id("team-panel");
  const member=(name:string)=>id("team-member").filter({hasText:"qa/"+name});
  const input=id("member-composer").locator("textarea");
  await expect(panel.locator("textarea:visible")).toHaveCount(0);
  await id("mb-composer-textarea").fill("Draft for Main Agent");
  await id("team-search").fill("Interview");
  await expect(id("team-member")).toHaveCount(1);
  await expect(id("team-member")).toContainText("qa/Mo");
  await id("team-search").fill("qa/Yi");
  await expect(id("team-member")).toHaveCount(1);
  await member("Yi").click();
  await id("member-address").click();
  await input.fill("Private draft for Yi");
  await member("Lin").click();
  await id("member-address").click();
  await expect(input).toHaveValue("");
  await input.fill("Draft for Lin");
  await member("Yi").click();
  await id("member-address").click();
  await expect(input).toHaveValue("Private draft for Yi");
  await expect(id("mb-composer-textarea")).toHaveCount(0);
  await id("member-quote").click();
  await expect(id("mb-composer-textarea")).toHaveValue("Draft for Main Agent\n\nQuote @Yi · v2\n> Yi reply 1");
  await id("mb-composer-textarea").fill("@Lin");
  await id("mb-composer-textarea").press("Enter");
  await expect(input).toHaveValue("Draft for Lin");
  await id("member-back").click();
  await page.setViewportSize({width:390,height:700});
  if (!await panel.isVisible()) {
    await id("mb-header-more-btn").click();
    await id("mb-menu-team").click();
  }
  await id("team-more").click();
  await id("agenda-open").click();
  await id("agenda-run").click();
  const turn=panel.locator("article[aria-current=true]");
  await expect(turn).toHaveAttribute("data-turn","Lin0");
  await expect(turn).toContainText("Lin reply 0");
  await expect(turn).toBeInViewport({ratio:0.8});
  await id("team-feed-tab").click();
  await id("team-feed").locator("article").filter({hasText:"Mo reply 0"}).getByRole("button",{name:/Interview/}).click();
  await expect(turn).toHaveAttribute("data-turn","Mo0");
  await expect(turn).toBeInViewport({ratio:0.8});
  expect(await panel.evaluate(el=>el.scrollWidth-el.clientWidth)).toBe(0);
  expect(writes).toBe(0);
  expect(errors).toEqual([]);
});

test("main chat proposes assignments without dispatching a draft",async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  await page.goto("/?project=ui-review&page=chat");
  for (const [message,goal,field] of [
    ["请一位成员评审邀请提示","请一位成员评审邀请提示","single-goal"],
    ["请团队一起优化邀请弹窗","请团队一起优化邀请弹窗","launch-goal"],
    ["/assign review the permissions","review the permissions","single-goal"],
    ["/team review in parallel","review in parallel","launch-goal"],
    ["/swarm review the dialog","review the dialog","launch-goal"],
  ]){
    await id("mb-composer-textarea").fill(message);
    await id("mb-composer-textarea").press("Enter");
    await expect(id(field)).toHaveValue(goal);
    await id("swarm-back").click();
  }
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("agent commands are discoverable without permanent controls and never submit a draft", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  await page.goto("/?project=ui-review&page=chat");
  const input=id("mb-composer-textarea");
  await input.fill("/");
  await expect(page.getByRole("option",{name:/^\/assign/})).toBeVisible();
  await expect(id("team-open")).toHaveCount(0);
  await expect(id("active-agents")).toHaveCount(0);
  await expect(page.getByRole("option",{name:/^\/swarm lite /})).toBeVisible();
  await page.getByRole("option",{name:/^\/swarm Coordinate/}).click();
  await expect(input).toHaveValue("/swarm ");
  await input.fill("/swarm");
  await input.press("Enter");
  await expect(id("mb-surface-tab-team")).toHaveText("Swarm");
  await expect(id("launch-destination")).toHaveValue("chat");
  await expect(id("launch-destination")).toBeHidden();
  await id("launch-settings").locator("summary").first().click();
  await expect(id("swarm-launch").getByLabel("Review checkout")).toHaveCount(0);
  await id("launch-destination").selectOption("existing");
  await expect(id("launch-channel")).toBeVisible();
  await expect(id("launch-confirm")).toBeDisabled();
  await id("swarm-back").click();
  await input.fill("/assign");
  await input.press("Enter");
  await expect(id("single-goal")).toBeVisible();
  await expect(id("mb-surface-tab-team")).toHaveText("Subagents");
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});
