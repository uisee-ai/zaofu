import { test, expect } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test("the directed composer stays on its topic, defaults to read only and closes on archival", async ({page}) => {
  const {errors, writes} = await installUiFixture(page);
  const channel = {channel_id:"ch-search", name:"Search", status:"open", members:[], messages:[], seq:1};
  const history = [{turn_id:"initial", state:"completed", created:"2026-12-16T09:00:00Z", active:false}];
  const swarm = {id:"bound", channel:"ch-search", parent:"parent", topic:"main", label:"QA", archived:"",
    members:["review","develop"].map(role=>({id:role, name:role, role, history, checkout_id:role+"-tree",
      branch:role, backend:"codex-headless"}))};
  const actions:Record<string,unknown>[]=[];
  await page.route("**/channels*", r=>r.fulfill({json:{channels:[channel]}}));
  await page.route("**/channels/ch-search**", r=>r.fulfill({json:channel}));
  let initialReads = 0;
  await page.route("**/main-bot/channel-teams?**", r=>{
    initialReads++;
    const params = new URL(r.request().url()).searchParams;
    expect(params.get("topic")).toBe("main");
    expect(params.get("channel")).toBe("ch-search");
    return r.fulfill({json:{swarms:[swarm]}});
  });
  await page.route("**/main-bot/threads/parent/team", r=>{
    actions.push(r.request().postDataJSON());
    swarm.archived="2026-12-17T07:00:00Z";
    return r.fulfill({json:{ok:true}});
  });
  await page.goto("/?project=ui-review&page=channels&channel=ch-search&thread=main&preview=swarm&swarm=bound");
  const byId=(id:string)=>page.getByTestId(id);
  await expect(byId("swarm-member")).toHaveCount(2);
  expect(initialReads).toBe(1);
  await expect(byId("swarm-execute")).toHaveCount(0);
  await byId("swarm-member").last().click();
  await byId("swarm-message").fill("Private question");
  await byId("swarm-execute").click();
  await expect(byId("swarm-message")).toHaveValue("");
  await byId("swarm-message").fill("Private execution draft");
  await byId("swarm-member").first().click();
  await byId("swarm-member").last().click();
  await expect(byId("swarm-message")).toHaveValue("Private question");
  await byId("channel-return").click();
  await expect(byId("channel-target")).toBeVisible();
  await expect(byId("swarm-message")).toHaveCount(0);
  await byId("channel-header-members").click();
  await byId("channel-swarm-open").click();
  await byId("swarm-member").last().click();
  await expect(byId("swarm-message")).toHaveValue("Private question");
  await byId("swarm-execute").click();
  await expect(byId("swarm-message")).toHaveValue("Private execution draft");
  await byId("swarm-member").first().click();
  await expect(byId("swarm-message")).toHaveValue("");
  await byId("swarm-member").last().click();
  await page.setViewportSize({width:390,height:844});
  await byId("swarm-message").fill("What did you find?");
  await expect(byId("swarm-send")).toBeInViewport();
  await byId("swarm-send").click();
  await expect(byId("swarm-message")).toHaveCount(0);
  expect(actions).toEqual([expect.objectContaining({action:"swarm_message", swarm:"bound", previous:"initial",
    channel:"ch-search",topic:"main",member:"develop",checkout_id:"develop-tree",mode:"ask"})]);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("a board shares only its goal and confirms the exact writer check", async ({page})=>{
  const {errors, writes} = await installUiFixture(page);
  const channel = {channel_id:"ch-search",name:"Search",status:"open",members:[],messages:[],seq:1};
  const members = ["PM","Dev","QA"].map(name=>({id:name,name,role:name==="Dev"?"develop":"review",
    branch:name,backend:"codex-headless",checkout_id:name+"-tree",
    history:[{turn_id:"seed-"+name,state:"completed",active:false,answer:"private message"}]}));
  const scope = {swarm:"bound",channel:"ch-search",topic:"main"};
  const check = {command:"python -m pytest -- test_contact.py",path:"test_contact.py",tree:"new-tree",
    blob:"test-blob",head:"HEAD-id",request_id:"check-for-this-version",checkout_id:"Dev-tree"};
  const board = {id:"board-id",phase:"pending",mode:"execute",armed:true,goal:"Preserve historical IDs",
    names:{PM:"PM",Dev:"Dev",QA:"QA"},posts:[{number:1,stage:"verify",state:"awaiting_check",sender:"Dev",
      target:"QA",check,body:"Review the change"}]};
  const requests:Record<string,unknown>[]=[];
  await page.route("**/channels*", r=>r.fulfill({json:{channels:[channel]}}));
  await page.route("**/channels/ch-search**",r=>r.fulfill({json:channel}));
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{
    ...scope,id:scope.swarm,label:"Import",parent:"parent",archived:"", members,boards:requests.length?[board]:[],
  }]}}));
  await page.route("**/main-bot/threads/parent/team",r=>{
    requests.push(r.request().postDataJSON());
    return r.fulfill({json:{ok:true,board}});
  });
  await page.route("**/main-bot/threads/Dev/review/checks",r=>{
    requests.push(r.request().postDataJSON());
    return r.fulfill({json:{check:{status:"passed",tree:check.tree,head:check.head}}});
  });
  await page.goto("/?project=ui-review&page=channels&channel=ch-search&thread=main&preview=swarm&swarm=bound");
  const byId=(id:string)=>page.getByTestId(id);
  await byId("swarm-board-open").click();
  await byId("board-goal").fill(board.goal);
  const mode = byId("swarm-board").getByRole("checkbox", {name:/Run writers in isolated/});
  await expect(mode).not.toBeChecked();
  await expect(byId("board-quality")).toBeChecked();
  await expect(byId("board-design")).toHaveValue("");
  await byId("board-design").selectOption("risk");
  await mode.check();
  await expect(byId("board-design")).toHaveCount(0);
  await byId("board-files").fill("contacts.py");
  await byId("board-test").fill(check.path);
  await byId("board-integration-test").fill("test_combined.py");
  await byId("board-start").click();
  await expect(byId("board-confirm-test")).toBeVisible();
  await expect(byId("swarm-board")).toContainText(check.tree);
  expect(requests).toEqual([expect.objectContaining({...scope,action:"swarm_board_start",mode:"execute",
    coordinator:"PM",verifier:"QA",goal:board.goal,confirmed:true,
    integration_test:"test_combined.py", scopes:{Dev:{files:["contacts.py"],test:check.path}},previous:{PM:"seed-PM",QA:"seed-QA",Dev:"seed-Dev"}})]);
  expect(requests[0]).not.toHaveProperty("design");
  expect(requests[0].quality).toBe(true);
  expect(JSON.stringify(requests)).not.toContain("private message");
  await byId("board-confirm-test").click();
  await expect.poll(()=>requests.length).toBe(2);
  expect(requests[1]).toEqual({...check,confirmed:true});
  await expect(byId("swarm-board")).toContainText("Check recorded");
  await expect(byId("board-confirm-test")).toHaveCount(0);
  board.posts[0]={...board.posts[0],check:{...check,tree:"changed-tree",request_id:"needs-new-confirmation"}};
  await page.evaluate(()=>window.dispatchEvent(new Event("focus")));
  await expect(byId("swarm-board")).toContainText("changed-tree");
  await expect(byId("board-confirm-test")).toBeEnabled();
  expect(requests).toHaveLength(2);
  const combined = {...check,checkout_id:board.id,tree:"combined-tree",request_id:"combined-request",
    path:"test_combined.py",command:"python -m pytest -- test_combined.py",version:"v2"};
  board.posts[0] = {...board.posts[0],stage:"team_verify",sender:"PM",check:combined};
  await expect(byId("board-confirm-combined")).toBeVisible();
  await expect(byId("swarm-board")).toContainText("combined-tree");
  expect(requests).toHaveLength(2);
  await byId("board-confirm-combined").click();
  await expect.poll(()=>requests.length).toBe(3);
  expect(requests[2]).toEqual({...scope,id:board.id,action:"swarm_board_check",check:combined,confirmed:true});
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

for (const format of ["inline", "markdown", "bare", "missing", "invalid"]) test(
  "Swarm resolves " + format + " citations from current checks and preserves Workflow input", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  const link={id:"bound",parent:"parent",channel:"ch-review",topic:"main",archived:"",label:"Review",roster:["PM","Dev","QA"]};
  const members=link.roster.map(name=>({
    id:name,name,role:"review",checkout_id:"linked",backend:"codex-headless",branch:"orders",
    turns:[{turn_id:"seed-"+name,active:false,current_attempt_id:"attempt-"+name,created:"2026-12-15T01:00:00Z",
      state:"completed",answer:"Private answer",message:"Private question",interactions:[]}],
  }));
  const proof = "artifact://artifact-version-" + "a".repeat(32);
  const retired = "artifact://artifact-version-" + "c".repeat(32);
  const independent = "artifact://artifact-version-" + "d".repeat(32);
  const citation = format === "bare" ? proof + "、" + proof + " [First check](" + retired + ")"
    : format === "missing" ? "" : format === "inline" ? "`" + proof + "` `" + retired + "` `artifact://artifact-version-missing`"
    : "[Combined test](" + proof + ")";
  const summary = "Reject duplicate refunds. " + citation + " [Unknown](artifact://unknown)";
  const board={id:"board-run",phase:"reviewed",mode:"ask",goal:"Order safety",coordinator:"PM",verifier:"QA",
    names:{PM:"PM",Dev:"Dev",QA:"QA"},summary,reason:"",
    posts:[{number:1,sender:"Dev",target:"PM",stage:"coordinate",state:"answered",body:"Retry?",answer:"Check the ledger",
      decision:"guide",turn_id:"answer"},
      {number:2,sender:"PM",target:"QA",stage:"team_verify",state:"answered",body:"Check",verdict:"revise",answer:"Duplicate"},
      {number:3,sender:"PM",target:"Dev",stage:"revise",ref:2,state:"answered",body:"Fix",answer:"Fixed"},
      {number:4,sender:"PM",target:"QA",stage:"team_verify",state:"answered",body:"Check",verdict:"pass",answer:"Verified"},
      {number:5,sender:"QA",target:"PM",stage:"draft",state:"answered",
        body:"Complete",answer:"Reject duplicate refunds.",turn_id:"draft-turn"},
      {number:6,sender:"PM",target:"QA",stage:"design_review",ref:5,state:"answered",
        body:"Check",answer:"Verified",verdict:"pass",turn_id:"final-turn"}],
    final_review:{draft:5,review:6,reviewer:"QA",verdict:"pass",versions:{Dev:"fixed"}},
    review_history:[
      {number:2,check_status:"failed",tree:"old-tree",verdict:"revise",owner:"Dev",
        superseded:true,artifact_ref:retired,digest:"sha256:"+"c".repeat(64)},
      {number:3,review:2,found_at:"team_verify"},
      {number:4,stage:"team_verify",check_status:"passed",tree:"new-tree",verdict:"pass",retest_of:2,
        artifact_ref:proof,digest:"sha256:"+"b".repeat(64)}],
    timeline:[{number:1,state:"running",at:10},...[1,2,3,4,5,6].map(number=>({number,state:"answered",at:10+2*number}))],
    progress:{turns_left:46,questions_left:7,authors:{Dev:{verified:true,pending:[],interventions_left:2,revisions_left:2}}}};
  const structured = format === "missing" || format === "bare";
  const check = {stage:"verify",state:"answered",owner:"Dev",verdict:"pass",check_status:"passed",
    digest:"sha256:"+"d".repeat(64),version:"fixed",artifact_ref:independent};
  const history = structured ? [
    {...check,number:1,version:"old",artifact_ref:retired}, {...check,number:3}, ...board.review_history,
  ] : format === "invalid" ? [
    {...check,number:1,version:"old"}, {...check,number:2,owner:"other",artifact_ref:retired},
    {...check,number:3,stage:"team_verify",artifact_ref:proof},
    {...check,number:4,stage:"team_verify",digest:"unverified"},
  ] : board.review_history;
  await page.route("**/main-bot/overview*",route=>route.fulfill({json:{
    default_thread_id:"parent",project_id:"ui-review",conversation_id:"kanban-agent:ui-review",
    threads:[{thread_id:"parent",title:"Orders",has_team:true,bucket:"active"}],counts:{},child_activities:[],
  }}));
  await page.route("**/main-bot/threads/parent/team**",r=>{
    expect(r.request().method()).toBe("GET");
    return r.fulfill({json:{members,swarms:[link]}});
  });
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{
    ...link,members:members.map(({turns,...m})=>({...m,history:turns})),boards:[{...board,review_history:history}],
    workflow_options:[{routeId:"general:scope",configDigest:"pinned"}],
  }]}}));
  const previews:Record<string,unknown>[]=[];
  await page.route("**/main-bot/workflow-preview",r=>{
    previews.push(r.request().postDataJSON());
    return r.fulfill({json:{ok:false,reason:"Stale route"}});
  });
  await page.goto("/?project=ui-review&page=chat");
  await id("mb-header-more-btn").click();
  await id("mb-menu-team").click();
  await id("main-swarm-open").click();
  await expect(id("board-progress")).toContainText("1/1");
  await id("board-play").click();
  await id("board-play").click();
  await expect(id("board-posts")).not.toContainText("Check the ledger");
  await expect(id("board-posts").locator("li")).toHaveCount(1);
  await expect(id("swarm-review-receipt")).toHaveCount(0);
  await page.getByRole("button",{name:"Exit replay"}).click();
  await expect(id("board-posts")).toContainText("Check the ledger");
  if (!structured && format !== "invalid") await expect(id("swarm-review-receipt")).toHaveText([
    "Combined test · Failed · old-tree · Returned to @Dev",
    "Combined review revision #2",
    "Combined test · Passed · new-tree · Retest of #2",
  ]);
  await id("board-summary").locator(":scope > summary").click();
  await expect(id("swarm-final-review")).toHaveText("Final review passed #6 · @QA · Draft #5 · Awaiting human acceptance");
  const records = id("swarm-evidence");
  await expect(records).toHaveCount(format === "invalid" ? 0 : structured ? 2 : 1);
  if (format === "invalid") {
    await expect(id("board-summary").locator("a[href^='artifact:']")).toHaveCount(0);
    expect(writes).toEqual([]);
    expect(errors).toEqual([]);
    return;
  }
  if (structured) {
    await expect(records.first().locator("summary")).toHaveText("#3 · Independent test");
    await expect(records.first().locator("input")).toHaveValue(independent);
    if (format === "bare") {
      await expect(id("board-summary")).not.toContainText(proof);
      await expect(id("board-summary")).toContainText("First check (#1 · Historical)");
      await expect(id("board-summary")).not.toContainText(retired);
      await expect(id("board-summary").locator("code").getByText("#4", {exact:true})).toHaveCount(2);
    }
  }
  const evidence = records.last();
  await expect(evidence).toContainText("Combined test");
  await expect(id("board-summary").locator("a[href^='artifact:']")).toHaveCount(0);
  await expect(id("board-summary").locator('[title^="Blocked URL"]')).toHaveCount(1);
  await evidence.locator("summary").click();
  await expect(evidence.getByRole("textbox", {name: "Evidence reference #4"})).toHaveValue(proof);
  await expect(evidence.getByText("Passed", {exact:true})).toBeVisible();
  await expect(evidence.getByText("new-tree", {exact:true})).toBeVisible();
  await expect(evidence.getByText("sha256:"+"b".repeat(64), {exact:true})).toBeVisible();
  await expect(evidence).toContainText("new-tree");
  await id("swarm-workflow").locator("summary").click();
  await expect(id("swarm-preview")).toBeDisabled();
  await id("swarm-workflow").locator("select").selectOption("general:scope");
  await page.evaluate(()=>window.dispatchEvent(new Event("focus")));
  await expect(id("swarm-preview")).toBeEnabled();
  expect(previews).toEqual([]);
  await id("swarm-preview").click();
  await expect.poll(()=>previews.length).toBe(1);
  expect(previews[0]).toMatchObject({route_id:"general:scope",config_digest:"pinned",
    objective:"Order safety\n\n"+summary+"\n\nFinal review passed #6 · @QA · Draft #5 · Awaiting human acceptance\n\nSwarm board-run · final-turn"});
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("activity distinguishes a queued follow-up from the running synthesis on retry", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const channel = {channel_id:"ch-follow",name:"Recovery",status:"open",members:[],seq:1,
    messages:[{message_id:"synth",thread_id:"main",role:"system",member_id:"zf-kernel",text:"Retrying synthesis",
      refs:{synthesis_request_id:"s1",synthesis_repair_id:"repair-1"}},
      {message_id:"next",thread_id:"main",role:"user",text:"@pm Reply"}],
    reply_requests:[
      {request_id:"r1",message_id:"synth",thread_id:"main",target_member_id:"pm",status:"running",run_generation:2},
      {request_id:"r2",message_id:"next",thread_id:"main",target_member_id:"pm",status:"queued",run_generation:1},
    ]};
  await page.route("**/channels*", r=>r.fulfill({json:{channels:[channel]}}));
  await page.route("**/channels/ch-follow**",r=>r.fulfill({json:channel}));
  await page.goto("/?project=ui-review&page=channels&channel=ch-follow&thread=main&preview=attention");
  const events=page.locator(".channel-events");
  await expect(events).toContainText("Synthesizing");
  await expect(events).toContainText("Retries · 1");
  await expect(events).toContainText("Queued behind this member’s synthesis");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("only the latest failed synthesis exposes its recovery action in current activity", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const channel = {channel_id:"ch-recover",name:"Recovery",status:"open",members:[],seq:1,
    messages:[{message_id:"brief",role:"user",text:"Review reservations",thread_id:"main"},
      ...["old","new"].map(id=>({message_id:id,thread_id:"main",role:"user",text:"Repair",refs:{synthesis_request_id:id}}))],
    synthesis_requests:["old","new"].map(id=>({thread_id:"main",request_id:id,recovery_reply_id:"r-"+id,status:"failed"})),
    reply_requests:["old","new"].map(id=>({request_id:"r-"+id,event_id:"e-"+id,message_id:id,thread_id:"main",
      target_member_id:"pm",status:"failed",failure_status:"delivery_unknown",run_generation:1})),
  };
  await page.route("**/channels*", r=>r.fulfill({json:{channels:[channel]}}));
  await page.route("**/channels/ch-recover**",r=>r.fulfill({json:channel}));
  await page.goto("/?project=ui-review&page=channels&channel=ch-recover&thread=main");
  await page.getByTestId("channel-header-failures").click({timeout:5000});
  const events=page.locator(".channel-events");
  await expect(events.locator("button.delivery-action-button")).toHaveCount(1);
  await expect(events.locator("button.delivery-action-button")).toBeVisible();
  const history=events.locator(".channel-reply-history");
  await expect(history).toContainText(/Original delivery outcome unknown|原回复投递结果未知/);
  await expect(events.getByRole("button",{name:"Check synthesis status"})).toHaveCount(1);
  await history.locator("summary").click();
  await expect(history.getByRole("button",{name:"Check synthesis status"})).toBeVisible();
  await expect(history.locator(".delivery-action-button")).toHaveCount(0);
  channel.synthesis_requests.push({thread_id:"main",request_id:"latest",recovery_reply_id:"",status:"requested"});
  await page.reload();
  await expect(page.getByTestId("channel-header-members")).toBeVisible();
  await expect(page.getByTestId("channel-header-failures")).toHaveCount(0);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("a design candidate stays unpublished through targeted rework", async ({page})=>{
  const {errors}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  const channel={channel_id:"ch-review",name:"Review",status:"open",members:[],messages:[],seq:1};
  const members=["PM","Dev","QA"].map(name=>({id:name,name,role:"review",checkout_id:"linked",
    history:[{turn_id:"seed-"+name,state:"completed",active:false}]}));
  const board={id:"board",phase:"pending",mode:"ask",design:"risk",profiles:["access"],armed:true,
    names:{PM:"PM",Dev:"Dev",QA:"QA"},goal:"Object safety",summary:"",
    posts:[
      {number:1,sender:"QA",target:"PM",stage:"draft",state:"answered",answer:"Unapproved proposal"},
      {number:2,ref:1,sender:"PM",target:"QA",stage:"design_review",state:"answered",verdict:"revise",
       answer:"Wrong owner",blocking:[{trigger:"Other user",steps:"Read object",failure:"Data leak",
         fix:"Check scope",expected:"Access denied"}],advice:["Shorten names"],questions:["Which region?"]},
      {number:3,ref:2,sender:"QA",target:"PM",stage:"draft",state:"running",body:"Repair access"}],
    timeline:[{number:1,state:"answered",at:1},{number:2,state:"running",at:2},{number:2,state:"answered",at:3}]};
  const requests:Record<string,unknown>[]=[];
  await page.route("**/channels*",r=>r.fulfill({json:{channels:[channel]}}));
  await page.route("**/channels/ch-review**",r=>r.fulfill({json:channel}));
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{
    id:"bound",label:"Review",channel:"ch-review",topic:"main",parent:"parent",archived:"",members,
    boards:requests.length?[board]:[],
  }]}}));
  await page.route("**/main-bot/threads/parent/team",r=>{
    requests.push(r.request().postDataJSON());
    return r.fulfill({json:{ok:true,board}});
  });
  await page.goto("/?project=ui-review&page=channels&channel=ch-review&thread=main&preview=swarm&swarm=bound");
  await id("swarm-board-open").click();
  await id("board-design").selectOption("risk");
  await id("board-goal").fill(board.goal);
  await id("board-start").click();
  await expect(id("design-status")).toContainText("1/2");
  expect(requests).toEqual([expect.objectContaining({mode:"ask",design:"risk",verifier:"QA",coordinator:"PM"})]);
  await expect(id("design-blocker")).toContainText("Access denied");
  await expect(id("board-posts")).toContainText("Shorten names");
  await expect(id("board-posts")).toContainText("Which region?");
  await expect(id("swarm-workflow")).toHaveCount(0);
  await expect(id("board-summary")).toHaveCount(0);
  await id("board-play").click();
  await id("board-play").click();
  await expect(id("design-blocker")).toHaveCount(0);
  expect(requests).toHaveLength(1);
  expect(errors).toEqual([]);
});

test("Main Agent commands keep Swarm sharing opt-in and preserve thread dividers", async ({page})=>{
  const dividers:Record<string,unknown>[]=[];
  const {errors,writes}=await installUiFixture(page,{dividers});
  const id=(name:string)=>page.getByTestId(name);
  const requests:Record<string,unknown>[]=[];
  await page.route("**/main-bot/overview*",route=>route.fulfill({json:{
    default_thread_id:"parent",project_id:"ui-review",conversation_id:"kanban-agent:ui-review",
    threads:[{thread_id:"parent",title:"Orders",bucket:"active"}],counts:{},child_activities:[],
  }}));
  await page.route("**/main-bot/providers",r=>r.fulfill({json:{providers:[
    {id:"codex-headless",available:true,reasons:{team:""}},
  ]}}));
  await page.route("**/main-bot/threads/parent/team**",r=>{
    if (r.request().method()==="GET") return r.fulfill({json:{members:[],swarms:[]}});
    requests.push(r.request().postDataJSON());
    return r.fulfill({json:{ok:true,link:{swarm:"new"}}});
  });
  await page.route("**/main-bot/threads/parent/compact",r=>{
    dividers.push({id:"test",kind:"compact",summary:"Current goal retained",created_at:"2026-12-16T09:00:00Z"});
    return r.fulfill({json:{ok:true,summary_id:"test",summary:"Current goal retained",covered_count:2,reset_backends:[]}});
  });
  await page.route("**/main-bot/threads/parent/clear",r=>{
    dividers.push({id:"clear",kind:"clear",summary:"",created_at:"2026-12-16T09:01:00Z"});
    return r.fulfill({json:{ok:true,reset_backends:[]}});
  });
  await page.goto("/?project=ui-review&page=chat");
  const send=async(text:string)=>{
    await id("mb-composer-textarea").fill(text);
    await id("mb-send-btn").click();
  };
  await send("/compact check the goal");
  await expect(id("mb-divider-compact")).toContainText("Current goal retained");
  await send("/clear");
  await expect(id("mb-divider-clear")).toBeVisible();
  await send("/swarm Investigate with 3 authors");
  await expect(id("launch-destination")).toHaveValue("chat");
  await expect(id("launch-count")).toHaveValue("3");
  await expect(id("swarm-launch").locator("select:visible")).toHaveCount(1);
  await expect(id("swarm-launch").locator('[name="lead"]')).toBeHidden();
  await expect(id("launch-quality")).toBeChecked();
  await id("launch-writers").check();
  await expect(id("launch-confirm")).toBeDisabled();
  await id("launch-writers").uncheck();
  await id("launch-goal").fill("Check retention");
  expect(requests).toHaveLength(0);
  await id("launch-confirm").click();
  await expect.poll(()=>requests.length).toBe(1);
  expect(requests[0]).toMatchObject({action:"swarm_launch",confirmed:true,destination:"chat",quality:true,mode:"ask",goal:"Check retention",
    lead:"PM",qa:"QA",head:"1234567",workers:[{name:"Worker-1"},{name:"Worker-2"},{name:"Worker-3"}]});
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("Swarm explains an unavailable Codex sandbox before manual retry", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const channel={channel_id:"ch-blocked",name:"Review",status:"open",members:[],messages:[],seq:1};
  const members=["PM","Dev","QA"].map(name=>({id:name,name,role:"review",checkout_id:"linked",
    history:[{turn_id:"seed-"+name,state:"failed",active:false}]}));
  const board={id:"board",phase:"pending",mode:"ask",armed:true,coordinator:"PM",verifier:"QA",
    names:{PM:"PM",Dev:"Dev",QA:"QA"},goal:"Review a CSV import",summary:"",
    pause:{member:"Dev",kind:"sandbox_unsupported",number:1,turn:"seed-Dev"},
    posts:[{number:1,sender:"PM",target:"Dev",stage:"work",state:"paused",body:"Inspect CSV"}]};
  await page.route("**/channels*", r=>r.fulfill({json:{channels:[channel]}}));
  await page.route("**/channels/ch-blocked**",r=>r.fulfill({json:channel}));
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{
    id:"bound",label:"Review",channel:"ch-blocked",topic:"main",parent:"parent",archived:"",members,boards:[board],
  }]}}));
  const requests:Record<string,unknown>[]=[];
  await page.route("**/main-bot/threads/parent/team", r=>{
    requests.push(r.request().postDataJSON());
    return r.fulfill({json:{ok:true,board}});
  });
  await page.goto("/?project=ui-review&page=channels&channel=ch-blocked&thread=main&preview=swarm&swarm=bound");
  await page.getByTestId("swarm-board-open").click();
  const pause=page.getByTestId("swarm-paused");
  await expect(pause).toContainText("Codex sandbox");
  await expect(pause).toContainText("zf doctor provider --backend codex");
  await expect(pause.getByTestId("swarm-model")).toHaveCount(0);
  await expect(pause.getByTestId("swarm-recover")).toHaveText("Retry after repair");
  await expect(page.getByTestId("board-summary")).toHaveCount(0);
  expect(requests).toEqual([]);
  await pause.getByTestId("swarm-recover").click();
  await expect.poll(()=>requests.length).toBe(1);
  expect(requests[0]).toMatchObject({action:"swarm_board_recover",member:"Dev",turn:"seed-Dev",
    confirmed:true,model:"",replace:false,name:""});
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

for (const targeted of [false, true]) test(targeted ? "a coordinator handoff can reassign just the blocked author"
  : "a missing business rule requires a versioned decision before replanning", async ({page})=>{
  const {errors}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  const channel={channel_id:"ch-decision",name:"Review",status:"open",members:[],messages:[],seq:1};
  const members=["PM","Dev","QA"].map(name=>({id:name,name,role:"review",checkout_id:"linked",
    history:[{turn_id:"seed-"+name,state:"completed",active:false}]}));
  const board={id:"board",phase:"pending",mode:"ask",quality:true,revision:2,armed:true,
    names:{PM:"PM",Dev:"Dev",QA:"QA"},coordinator:"PM",verifier:"QA",goal:"48 hours",summary:"",
    ...(targeted ? {rework_author:"Dev",verified:{Scope:"v2"},names:{PM:"PM",Dev:"Dev",QA:"QA",Scope:"Scope"}} : {}),
    clarification:{number:1,version:"v3",question:"Which starting event?"},
    posts:[{number:2,sender:"PM",target:"Dev",stage:"work",state:"running",turn_id:targeted ? "other" : "seed-Dev"},
      {number:1,sender:"Dev",target:"QA",stage:"verify",state:"answered",verdict:"clarify",
      probes:[{input:"t=0",expected:"unspecified",observed:"unconfirmed",status:"unspecified"}]}]};
  const requests:Record<string,unknown>[]=[];
  await page.route("**/channels*",r=>r.fulfill({json:{channels:[channel]}}));
  await page.route("**/channels/ch-decision**",r=>r.fulfill({json:channel}));
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{
    id:"bound",label:"Review",channel:"ch-decision",topic:"main",parent:"parent",archived:"",members,boards:[board],
  }]}}));
  await page.route("**/main-bot/threads/parent/team",r=>{
    requests.push(r.request().postDataJSON());
    return r.fulfill({json:{ok:true,board}});
  });
  await page.goto("/?project=ui-review&page=channels&channel=ch-decision&thread=main&preview=swarm&swarm=bound");
  await id("swarm-board-open").click();
  await expect(id("swarm-clarification")).toContainText("Which starting event?");
  await expect(id("swarm-probe")).toContainText("t=0");
  await expect(id("board-posts").locator('[data-number="2"]')).toContainText(
    targeted ? "Running" : "Completed · Awaiting decision",
  );
  await expect(id("board-summary")).toHaveCount(0);
  await expect(id("swarm-recover")).toHaveCount(0);
  await expect(id("swarm-resolve")).toBeDisabled();
  if (targeted) {
    await expect(id("swarm-resolve-author")).toBeDisabled();
    await expect(id("swarm-resolve-author")).toContainText("@Dev");
  } else await expect(id("swarm-resolve-author")).toHaveCount(0);
  await id("swarm-goal-change").fill("48 hours from assignment");
  await id(targeted ? "swarm-resolve-author" : "swarm-resolve").click();
  await expect.poll(()=>requests.length).toBe(1);
  expect(requests[0]).toMatchObject({action:"swarm_board_change",revision:2,resolution:"v3",
    confirmed:true,goal:"48 hours from assignment"});
  if (targeted) expect(requests[0].affected).toEqual(["Dev"]);
  else expect(requests[0]).not.toHaveProperty("affected");
  expect(errors).toEqual([]);
});

test("Team opens a scoped board, its handoffs and a member without submitting a turn", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const id=(testId:string)=>page.getByTestId(testId);
  const names={PM:"Coordinator",Dev:"North",QA:"Verifier",Old:"Former"};
  const link={id:"bound",parent:"parent",channel:"ch-orders",topic:"main",archived:"",phase:"reviewed",
    label:"Refunds",roster:["PM","Dev","QA"]};
  const members=link.roster.map(key=>({
    id:key,name:names[key as keyof typeof names],role:"review",checkout_id:"linked",backend:"codex-headless",branch:"orders",
    turns:[{turn_id:"seed-"+key,active:false,area:"board:run",created:"2026-12-15T01:00:00Z",
      state:"completed",answer:key==="QA" ? JSON.stringify({version:"hidden-id",evidence:"Ledger reviewed"}) : "Private "+key,
      message:"Private prompt",interactions:[]}],
  }));
  const board={id:"run",phase:"reviewed",mode:"ask",goal:"Review order safety",coordinator:"PM",verifier:"QA",
    names,models:{Dev:"test-model"},retired:["Old"],summary:"Order review",reason:"",
    posts:[
      {number:1,sender:"PM",target:"Dev",stage:"work",state:"answered",body:"Check orders",answer:"Initial work"},
      {number:2,sender:"Dev",target:"QA",stage:"verify",state:"answered",body:"Check the ledger",answer:"Ledger reviewed"},
      {number:3,sender:"PM",target:"Dev",stage:"revise",state:"answered",body:"Retry",answer:"Retry was safe. ".repeat(18)},
    ],timeline:[{number:1,state:"running",at:10},{number:1,state:"answered",at:11},
      {number:2,state:"running",at:12},{number:2,state:"answered",at:13},{number:3,state:"answered",at:14}]};
  await page.route("**/main-bot/overview*",r=>r.fulfill({json:{
    default_thread_id:"parent",project_id:"ui-review",conversation_id:"kanban-agent:ui-review",
    threads:[{thread_id:"parent",title:"Orders",has_team:true,bucket:"active"}],counts:{},child_activities:[],
  }}));
  await page.route("**/main-bot/threads/parent/team**",r=>{
    expect(r.request().method()).toBe("GET");
    return r.fulfill({json:{members,swarms:[link]}});
  });
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{
    ...link,members:members.map(({turns,...m})=>({...m,history:turns})),boards:[board],
  }]}}));
  await page.goto("/?project=ui-review&page=chat");
  await expect(id("team-summary")).toContainText("Ledger reviewed");
  await expect(id("team-summary")).not.toContainText("hidden-id");
  await id("summary-swarm-open").press("Enter");
  await expect(id("swarm-workspace")).toBeVisible();
  await expect(id("team-member")).toHaveCount(0);
  await expect(id("swarm-board")).not.toContainText(/Private (Dev|PM|prompt)/);
  await id("board-filter").click();
  await page.getByLabel("From",{exact:true}).selectOption("PM");
  await page.getByLabel("To",{exact:true}).selectOption("Dev");
  const items=id("board-posts").locator(":scope > li");
  await expect(items).toHaveCount(2);
  await page.getByPlaceholder("Find posts or #").fill("#3");
  await expect(items).toHaveCount(1);
  await items.getByRole("button",{name:"Read more"}).click();
  await expect(items).toContainText(board.posts[2].answer.trim());
  await page.getByRole("button",{name:"Clear filters"}).click();
  await expect(items).toHaveCount(3);
  await id("board-tab-graph").press("Space");
  const graph=id("swarm-graph");
  await expect(graph.getByRole("img")).toBeVisible();
  await expect(graph.locator(".zs-route")).toHaveCount(2);
  await expect(graph.locator(".zs-route").first()).toContainText("2");
  await graph.locator(".zs-route").first().click();
  await expect(graph.locator(".zs-route").first()).toHaveAttribute("aria-pressed","true");
  await page.getByRole("slider",{name:"Replay position"}).press("Home");
  await expect(graph.locator(".zs-route")).toHaveCount(1);
  await expect(graph).not.toContainText("Verifier");
  await id("board-tab-posts").click();
  await expect(items).toHaveCount(1);
  await expect(id("board-posts")).not.toContainText("Initial work");
  await page.getByRole("button",{name:"Next step"}).click();
  await expect(id("board-posts")).toContainText("Initial work");
  await id("board-tab-members").click();
  await expect(id("replay-frame")).toHaveCount(0);
  await expect(id("board-members").getByText("@Former")).not.toBeVisible();
  await page.getByPlaceholder("Search members, roles or models").fill("test-model");
  await expect(id("board-members").getByRole("button")).toHaveCount(1);
  await id("board-members").getByRole("button",{name:"Open member conversation @North"}).press("Enter");
  await expect(page.locator(".zt-inspector")).toContainText("Private Dev");
  await id("main-swarm-open").click();
  await expect(id("board-posts")).toBeVisible();
  await id("swarm-back").click();
  await id("team-add").click();
  await id("team-new-swarm").click();
  await expect(id("launch-writers")).not.toBeChecked();
  await expect(id("launch-confirm")).toBeDisabled();
  await id("swarm-back").click();
  await expect(id("team-member")).toHaveCount(3);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("narrow Channel follows new board posts locally and keeps private history separate",async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const id=(testId:string)=>page.getByTestId(testId);
  const channel={channel_id:"ch-orders",name:"Orders",status:"open",members:[],messages:[],seq:1};
  const members=["PM","Dev","QA"].map(name=>({id:name,name,role:"review",branch:"review",backend:"codex-headless",
    checkout_id:"linked",history:[{turn_id:"seed-"+name,state:"completed",active:false,answer:"Private "+name}]}));
  const post=(number:number)=>({number,sender:"PM",target:"Dev",state:"answered",stage:"work",body:"Task "+number,answer:"Update "+number});
  const board={id:"current",phase:"pending",mode:"ask",armed:true,goal:"Invoices",coordinator:"PM",verifier:"QA",
    names:{PM:"PM",Dev:"Dev",QA:"QA"},posts:[post(1)]};
  await page.route("**/channels*",r=>r.fulfill({json:{channels:[channel]}}));
  await page.route("**/channels/ch-orders**",r=>r.fulfill({json:channel}));
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{
    id:"bound",label:"Orders",parent:"parent",archived:"",members,channel:"ch-orders",topic:"main",boards:[board],
  }]}}));
  await page.setViewportSize({width:390,height:844});
  await page.goto("/?project=ui-review&page=channels&channel=ch-orders&thread=main&preview=swarm&swarm=bound");
  await expect(id("board-follow")).toHaveAttribute("aria-pressed","false");
  await expect(id("board-posts")).not.toContainText("Private");
  await id("board-tab-members").click();
  board.posts.push(post(2));
  await page.evaluate(()=>window.dispatchEvent(new Event("focus")));
  await expect(id("board-members")).toContainText("#2");
  await id("board-tab-posts").click();
  await expect(id("board-new")).toContainText("1 update");
  await id("board-new").click();
  await expect(id("board-new")).toHaveCount(0);
  await id("board-follow").click();
  await expect(id("board-follow")).toHaveAttribute("aria-pressed","true");
  board.posts.push(...Array.from({length:12},(_,i)=>post(i+3)));
  await page.evaluate(()=>window.dispatchEvent(new Event("focus")));
  await expect(id("board-posts").getByText("Update 14",{exact:true})).toBeInViewport();
  await expect(id("board-new")).toHaveCount(0);
  await expect(id("swarm-board").evaluate(e=>e.scrollWidth<=e.clientWidth+1)).resolves.toBe(true);
  await id("board-tab-members").click();
  await id("board-members").getByRole("button",{name:"Open member conversation @Dev"}).click();
  await expect(page).toHaveURL(/member=Dev/);
  await expect(id("channel-swarm")).toContainText("Private Dev");
  await page.reload();
  await expect(id("channel-swarm")).toContainText("Private Dev");
  await id("swarm-board-open").click();
  await expect(page).not.toHaveURL(/member=Dev/);
  board.phase="reviewed";
  await page.reload();
  await expect(id("board-phase")).toHaveAttribute("data-phase","reviewed");
  await expect(id("channel-swarm")).not.toContainText("Private Dev");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("the chat decision is unique, scoped, and waits for explicit confirmation", async ({page},testInfo)=>{
  const {errors}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  const link={id:"rule",parent:"parent",channel:"ch-csv",topic:"main",archived:"",phase:"pending",
    label:"CSV import",roster:["PM","Rows","QA"]};
  const board={id:"rule-review",phase:"pending",mode:"ask",quality:true,revision:2,armed:true,
    names:{PM:"PM",Rows:"Rows",QA:"QA"},coordinator:"PM",verifier:"QA",goal:"Check CSV error locations",
    summary:"",reason:"",rework_author:"Rows",clarification:{number:2,version:"rule-v2",
      question:"Which line should be shown?\nA. File line\nB. Data row"},
    posts:[{number:1,sender:"PM",target:"Rows",stage:"work",state:"answered",body:"Offsets",answer:"Check row offsets"}]};
  const members=link.roster.map(name=>({id:name,name,role:"review",checkout_id:"primary",backend:"codex-headless",branch:"csv",
    turns:[{turn_id:name,created:"2026-12-30T09:00:00Z",active:false,state:"completed",message:"private message",area:"board:run",answer:"",interactions:[]}]}));
  const requests:Record<string,unknown>[]=[];
  await page.route("**/main-bot/overview*",r=>r.fulfill({json:{default_thread_id:"parent",project_id:"ui-review",
    conversation_id:"kanban-agent:ui-review",threads:[{thread_id:"parent",title:"Import",has_team:true,bucket:"active"}],
    counts:{},child_activities:[]}}));
  await page.route("**/main-bot/threads/parent/team**",r=>{
    if(r.request().method()==="GET")return r.fulfill({json:{members,swarms:[link]}});
    requests.push(r.request().postDataJSON());
    return r.fulfill({json:{ok:true}});
  });
  const reviewed={...board,phase:"reviewed",round:2,version:"delivery-2",summary:"Import ready",clarification:undefined,posts:[...board.posts,
    {number:2,sender:"Rows",target:"QA",stage:"verify",state:"answered",answer:"Individual check passed"},
    {number:3,sender:"PM",target:"QA",stage:"design_review",state:"answered",answer:"Final report verified"}]};
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{...link,
    members:members.map(m=>({...m,history:m.turns})),boards:requests.length ? [
      requests.length>1 ? {...reviewed, acceptance:{version:"delivery-2",at:"2026-12-30T09:05:00Z"}} : reviewed,
      {...reviewed,id:"old",version:"delivery-1",round:1,summary:"Superseded report"},
    ] : [board]}]}}));
  await page.goto("/?project=ui-review&page=chat");
  await id("summary-swarm-open").click();
  await expect(id("swarm-graph")).toBeVisible();
  await expect(id("swarm-clarification")).toHaveCount(1);
  await expect(id("swarm-resolve-author")).toBeDisabled();
  await page.getByRole("button",{name:"File line",exact:true}).click();
  await expect(id("swarm-goal-change")).toHaveValue("File line");
  expect(requests).toEqual([]);
  await id("swarm-resolve-author").scrollIntoViewIfNeeded();
  await testInfo.attach("decision",{body:await page.screenshot(),contentType:"image/png"});
  await id("swarm-resolve-author").click();
  await expect.poll(()=>requests.length).toBe(1);
  expect(requests[0]).toMatchObject({action:"swarm_board_change",id:board.id,swarm:"rule",
    goal:board.goal+"\nFile line",resolution:"rule-v2",revision:2,affected:["Rows"],confirmed:true});
  await expect(id("swarm-digest")).toContainText("Final report verified");
  await expect(id("swarm-digest")).not.toContainText("Individual check passed");
  await expect(id("swarm-clarification")).toHaveCount(0);
  await page.setViewportSize({width:390,height:844});
  await page.getByRole("button",{name:"Close context panel"}).click();
  await id("mb-composer-textarea").fill("Unsent question");
  await id("summary-swarm-open").click();
  await page.getByRole("button",{name:"Graph",exact:true}).click();
  await testInfo.attach("compactGraph",{body:await page.screenshot(),contentType:"image/png"});
  await id("swarm-graph").getByRole("button",{name:"Rows Answered"}).click();
  await expect(page.locator(".zt-inspector")).toContainText("Rows");
  await page.getByRole("button",{name:"Close context panel"}).click();
  await expect(id("mb-composer-textarea")).toHaveValue("Unsent question");
  expect(requests).toHaveLength(1);
  await id("team-review").click();
  await id("swarm-digest").getByText("History · Read only · v1").click();
  await expect(id("swarm-digest")).toContainText("Superseded report");
  await expect(id("team-accept")).toHaveCount(1);
  await expect(id("team-accept")).toHaveText("Accept v2");
  expect(requests).toHaveLength(1);
  await id("team-accept").click();
  await expect(id("team-receipt")).toContainText("Not merged");
  await expect(id("team-accept")).toHaveCount(0);
  expect(requests).toHaveLength(2);
  expect(requests[1]).toMatchObject({action:"swarm_board_accept",id:board.id,swarm:"rule",
    topic:"main",channel:"ch-csv",version:"delivery-2",confirmed:true});
  expect(errors).toEqual([]);
});

test("a compact chat opens a new read-only draft and rejects overlapping worker scopes", async ({page},testInfo)=>{
  await page.setViewportSize({width:390,height:844});
  const {errors}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  const writes:unknown[]=[];
  await page.route("**/main-bot/providers",r=>r.fulfill({json:{providers:[
    {id:"codex-headless",available:true,reasons:{team:""}},
  ]}}));
  await page.route("**/main-bot/threads/*/team**",r=>{
    if(r.request().method()!=="GET")writes.push(r.request().postDataJSON());
    return r.fulfill({json:{members:[],swarms:[]}});
  });
  await page.route("**/main-bot/checkouts*",r=>r.fulfill({json:{host:"local",default_id:"primary",branches:["main"],
    worktrees:["primary","messages","rows"].map(name=>({id:name,branch:name==="primary"?"main":"dev/"+name,
      name,path:"/sample/"+name,linked:name!=="primary",head:"1234567"}))}}));
  await page.route("**/main-bot/files?**",r=>r.fulfill({json:{items:["rows.py","messages.py","test_rows.py","test_messages.py",
    "test_combined.py"].map(path=>({path,kind:"text",size:20}))}}));
  await page.goto("/?project=ui-review&page=chat");
  await id("mb-composer-textarea").fill("Keep this private draft");
  await expect(id("swarm-open-draft")).toHaveCount(0);
  await id("mb-header-more-btn").click();
  await id("mb-menu-team").click();
  await id("team-add").click();
  await expect(id("single-goal")).toHaveValue("");
  await expect(id("single-launch").locator('[name="checkout"]')).toHaveCount(0);
  await id("single-goal").fill("Check invitations");
  await id("team-new-swarm").click();
  await expect(id("launch-goal")).toHaveValue("Check invitations");
  await id("launch-goal").fill("");
  await expect(id("launch-goal")).toHaveValue("");
  await expect(id("launch-writers")).not.toBeChecked();
  await id("launch-goal").fill("Edit rows.py and messages.py with 2 workers");
  await expect(id("swarm-launch").locator("select:visible")).toHaveCount(1);
  await expect(id("swarm-launch").getByLabel("Review checkout")).toHaveCount(0);
  await testInfo.attach("simple",{body:await page.screenshot(),contentType:"image/png"});
  await id("launch-writers").check();
  await expect(id("launch-confirm")).toBeEnabled();
  const launch=id("swarm-launch");
  await expect(launch.locator('[name="tree0"]')).toHaveValue("rows");
  await expect(launch.locator('[name="tree1"]')).toHaveValue("messages");
  await expect(launch.evaluate(e=>e.scrollWidth<=e.clientWidth+1)).resolves.toBe(true);
  await testInfo.attach("compact",{body:await page.screenshot(),contentType:"image/png"});
  await launch.locator(".zs-scopes summary").first().click();
  await launch.locator('[name="files0"]').fill("messages.py");
  await expect(id("launch-confirm")).toBeDisabled();
  await expect(launch).toContainText("Allowed files must be distinct");
  await id("swarm-back").click();
  await expect(id("mb-composer-textarea")).toHaveValue("Keep this private draft");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("an individual Channel follow-up keeps the chat-only receipt and counts only independent work", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  const solo={id:"copy",parent:"parent",channel:"ch-copy",topic:"main",archived:"",label:"Copy",roster:["Writer"]};
  const link={...solo,id:"shared",channel:"",topic:"shared",label:"Archive",phase:"accepted",roster:["PM","Worker","QA"]};
  const members=[...link.roster,"Writer"].map(name=>({
    id:name,name,role:"review",checkout_id:"linked",backend:"codex-headless",branch:"orders",
    turns:[{turn_id:"seed-"+name,active:false,area:name==="Writer"?"copy":"board:run",created:"2026-12-15T01:00:00Z",
      state:"completed",answer:"Answer "+name,message:"Prompt",interactions:[]}],
  }));
  await page.route("**/main-bot/overview*",r=>r.fulfill({json:{
    default_thread_id:"parent",project_id:"ui-review",conversation_id:"kanban-agent:ui-review",
    threads:[{thread_id:"parent",title:"Orders",has_team:true,bucket:"active"}],counts:{},child_activities:[],
  }}));
  await page.route("**/main-bot/threads/parent/team**",r=>r.fulfill({json:{members,swarms:[solo,link]}}));
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{...link,members:[],boards:[{
    id:"review",phase:"reviewed",round:1,mode:"ask",version:"result",summary:"Reviewed archive",goal:"Test",
    names:{PM:"PM",Worker:"Worker",QA:"QA"},posts:[],acceptance:{at:"2026-12-30T21:30:00Z",version:"result"},
  }]}]}}));
  await page.goto("/?project=ui-review&page=chat");
  await expect(id("team-receipt")).toContainText("Accepted");
  await expect(id("team-summary").locator("article")).toHaveCount(1);
  await expect(id("team-summary")).toContainText("Answer Writer");
  await expect(id("team-summary").getByRole("link",{name:/Channel/})).toHaveAttribute("href",/channel=ch-copy/);
  await expect(id("active-agents")).toHaveCount(0);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("Lite is read-only, skips QA and reserves names even before the first worker starts", async ({page})=>{
  const {errors}=await installUiFixture(page);
  const id=(key:string)=>page.getByTestId(key);
  const calls:Record<string,unknown>[]=[];
  await page.route("**/main-bot/providers",r=>r.fulfill({json:{providers:[
    {id:"codex-headless",available:true,reasons:{team:""}},
  ]}}));
  await page.route("**/main-bot/overview*",r=>r.fulfill({json:{default_thread_id:"parent",project_id:"ui-review",
    threads:[{thread_id:"parent",title:"Notes",bucket:"active",has_team:true}],counts:{},child_activities:[]}}));
  await page.route("**/main-bot/threads/parent/team**",r=>{
    if(r.request().method()==="POST")calls.push(r.request().postDataJSON());
    return r.fulfill({json:{ok:true,members:[],swarms:[{id:"prior",parent:"parent",roster:[],names:["PM","Worker-1"],phase:"pending",topic:"prior"}]}});
  });
  await page.goto("/?project=ui-review&page=chat");
  await id("mb-composer-textarea").fill("/swarm lite Assess Undo");
  await id("mb-send-btn").click();
  await expect(id("launch-lite")).toHaveAttribute("aria-pressed","true");
  await expect(id("launch-goal")).toHaveValue("Assess Undo");
  await expect(id("launch-quality")).toHaveCount(0);
  await expect(id("swarm-launch").locator('[name="lead"]')).toHaveValue("PM-2");
  await id("launch-confirm").click();
  await expect.poll(()=>calls.length).toBe(1);
  expect(calls[0]).toMatchObject({action:"swarm_launch",mode:"ask",lite:true,quality:false,destination:"chat",
    workers:[{name:"Worker-1-2"},{name:"Worker-2"}]});
  expect(calls[0].qa).toBeUndefined();
  expect(errors).toEqual([]);
});

test("accepted handoff stays optional and revalidates the exact version before sending", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const id=(key:string)=>page.getByTestId(key);
  const receipt={checkout_id:"primary",head:"1234567",source:"swarm-one",version:"sha256:receipt",label:"Undo"};
  let stale=true;
  await page.route("**/main-bot/overview*",r=>r.fulfill({json:{default_thread_id:"parent",project_id:"ui-review",
    threads:[{thread_id:"parent",title:"Notes",bucket:"active",has_team:true}],counts:{},child_activities:[]}}));
  await page.route("**/main-bot/threads/parent/team**",r=>{
    if(new URL(r.request().url()).searchParams.has("accepted"))
      return r.fulfill({json:{accepted:{...receipt,version:stale?"old":receipt.version,summary:"Restore once"}}});
    return r.fulfill({json:{members:[],accepted:receipt}});
  });
  await page.goto("/?project=ui-review&page=chat");
  const input=id("mb-composer-textarea");
  await input.fill("Hello");
  await expect(id("accepted-delivery")).toHaveCount(0);
  await input.fill("Use the accepted plan");
  await id("accepted-delivery").getByRole("button").click();
  await expect(id("accepted-delivery")).toHaveCount(0);
  await input.fill("Use the accepted plan please");
  await expect(id("accepted-delivery")).toHaveCount(0);
  await input.fill("");
  await input.fill("按刚才验收的方案实现");
  await expect(id("accepted-delivery")).toContainText("Undo");
  await id("mb-send-btn").click();
  await expect(page.getByText(/Could not verify the accepted version/)).toBeVisible();
  expect(writes).toHaveLength(0);
  stale=false;
  await id("mb-send-btn").click();
  await expect.poll(()=>JSON.stringify(writes)).toContain("Restore once");
  expect(writes).toHaveLength(1);
  expect(errors).toEqual([]);
});

test("host test preflight never launches and changing the goal invalidates approval", async ({page},testInfo)=>{
  const {errors}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  const calls:Record<string,unknown>[]=[];
  const until=Math.floor(Date.now()/1000)+900;
  await page.route("**/main-bot/providers",r=>r.fulfill({json:{providers:[
    {id:"codex-headless",available:true,reasons:{team:""}},
  ]}}));
  await page.route("**/main-bot/threads/*/team**",r=>{
    if(r.request().method()==="GET")return r.fulfill({json:{members:[],swarms:[]}});
    const body=r.request().postDataJSON();
    calls.push(body);
    if(body.action==="swarm_scope")return r.fulfill({json:{ok:true,scope:{
      version:"scope-"+calls.length,until,writers:[{name:"Rows",checkout:"rows",head:"1234567",tree:"abc",
        files:["rows.py"],test:{command:"python -I -B -m pytest -- ./test_rows.py",path:"test_rows.py",blob:"b1"}}]}}});
    return r.fulfill({json:{ok:true,link:{swarm:"approved"}}});
  });
  await page.route("**/main-bot/checkouts*",r=>r.fulfill({json:{host:"local",default_id:"primary",branches:["main"],
    worktrees:["primary","rows"].map(name=>({id:name,branch:name==="primary"?"main":"dev/rows",
      name,path:"/sample/"+name,linked:name!=="primary",head:"1234567"}))}}));
  await page.route("**/main-bot/files?**",r=>r.fulfill({json:{items:["rows.py","test_rows.py"].map(path=>({path,kind:"text",size:20}))}}));
  await page.goto("/?project=ui-review&page=chat");
  await id("mb-composer-textarea").fill("/swarm Edit rows.py with 1 worker");
  await id("mb-send-btn").click();
  await id("launch-writers").check();
  await expect(id("launch-batch")).not.toBeChecked();
  await id("launch-batch").check();
  await id("launch-confirm").click();
  await expect(id("test-scope")).toContainText("pytest -- ./test_rows.py");
  expect(calls.map(c=>c.action)).toEqual(["swarm_scope"]);
  await id("launch-goal").fill("Adjust rows.py with 1 worker");
  await expect(id("test-scope")).toHaveCount(0);
  await id("launch-confirm").click();
  await expect(id("test-scope")).toBeVisible();
  await testInfo.attach("scope",{body:await page.screenshot(),contentType:"image/png"});
  await id("launch-confirm").click();
  await expect.poll(()=>calls.length).toBe(3);
  expect(calls[2]).toMatchObject({action:"swarm_launch",request_id:calls[1].request_id,test_scope:{version:"scope-2",until,confirmed:true}});
  expect(errors).toEqual([]);
});

test("read-only drafts follow the chat worktree without requesting a second selection", async ({page})=>{
  const {errors}=await installUiFixture(page);
  const calls:Record<string,unknown>[]=[];
  const id=(key:string)=>page.getByTestId(key);
  await page.route("**/main-bot/providers",r=>r.fulfill({json:{providers:[
    {id:"codex-headless",available:true,reasons:{team:""}},
  ]}}));
  await page.route("**/main-bot/threads/*/team**",r=>{
    if(r.request().method()==="POST")calls.push(r.request().postDataJSON());
    return r.fulfill({json:{ok:true,members:[],swarms:[],link:{swarm:"new"}}});
  });
  await page.goto("/?project=ui-review&page=chat");
  await id("mb-composer-textarea").fill("/swarm lite Check Undo");
  await id("mb-send-btn").click();
  await expect(id("launch-settings")).toContainText("main");
  await page.getByRole("group",{name:"Git workspace"}).getByRole("combobox",{name:"Worktree"}).selectOption("linked");
  await expect(id("launch-settings")).toContainText("feature");
  await expect(id("launch-goal")).toHaveValue("Check Undo");
  await expect(id("swarm-launch").getByLabel("Review checkout")).toHaveCount(0);
  expect(calls).toEqual([]);
  await id("launch-confirm").click();
  await expect.poll(()=>calls.length).toBe(1);
  expect(calls[0]).toMatchObject({lite:true,mode:"ask",checkout_id:"linked",head:"7654321"});
  expect(errors).toEqual([]);
});

test("a later chat prompt folds finished boards but never hides an active decision", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const link={id:"review",parent:"parent",channel:"ch-csv",topic:"main",archived:"",phase:"summarized",
    label:"CSV import",roster:["PM"],attention:false};
  const date="2026-12-30T09:01:00Z";
  const board={id:"csv",phase:"summarized",mode:"ask",lite:true,armed:true,round:1,
    names:{PM:"PM"},coordinator:"PM",goal:"Review imports",summary:"Skip duplicates",reason:"",
    posts:[],timeline:[{at:Date.parse(date)/1000,state:"answered",number:2}]};
  const members=[{id:"PM",name:"PM",role:"review",checkout_id:"primary",backend:"codex-headless",branch:"csv",
    turns:[{turn_id:"turn",created:date,updated_at:date,active:false,state:"completed",message:"Review",area:"board:csv",answer:"",interactions:[]}]}];
  await page.route("**/main-bot/overview*",r=>r.fulfill({json:{default_thread_id:"parent",project_id:"ui-review",
    threads:[{thread_id:"parent",title:"Notes",bucket:"active",has_team:true}],counts:{},child_activities:[]}}));
  await page.route("**/main-bot/threads/parent/team**",r=>r.fulfill({json:{members,swarms:[link]}}));
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{...link,
    members:members.map(m=>({...m,history:m.turns})),boards:[board]}]}}));
  let prompt="2026-12-30T09:00:00Z";
  await page.route("**/webchat/runtime?**",r=>r.fulfill({json:{project_id:"ui-review",thread_id:"parent",
    conversation_id:new URL(r.request().url()).searchParams.get("conversation_id"),capabilities:{},
    interactions:[],queue:[],threads:[],turns:[],artifacts:[],messages:[
      {role:"user",message_id:"prompt",created_at:prompt,content:"Which rows?"}]} }));
  await page.goto("/?project=ui-review&page=chat");
  const digest=page.getByTestId("swarm-digest");
  await expect(digest).toBeVisible();
  prompt="2026-12-30T09:02:00Z";
  await page.reload();
  const summary=page.getByText("Swarm · 1 board · 1 awaiting acceptance");
  await expect(summary).toBeVisible();
  await expect(digest).toBeHidden();
  await summary.click();
  await expect(digest).toBeVisible();
  link.phase=board.phase="pending";
  link.attention=true;
  Object.assign(board,{clarification:{number:2,version:"v2",question:"Which row?"},summary:""});
  await page.reload();
  await expect(page.getByTestId("swarm-clarification")).toBeVisible();
  await expect(summary).toHaveCount(0);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("Swarm delivery citations open the exact checkout line without navigating", async ({page})=>{
  const {errors,writes}=await installUiFixture(page);
  const id=(name:string)=>page.getByTestId(name);
  const link={id:"bound",parent:"parent",channel:"ch-orders",topic:"main",archived:"",phase:"reviewed",
    label:"Orders",roster:["PM","Dev","QA"]};
  const members=link.roster.map(name=>({id:name,name,role:"review",checkout_id:"primary",backend:"codex-headless",branch:"main",
    turns:[{turn_id:"seed-"+name,state:"completed",active:false,area:"board:run",created:"2026-12-15T01:00:00Z",answer:"Ok",message:"Scope",interactions:[]}]}));
  const summary="docs/export.md:3 · `desk/queue.py:4–5` · [Source](/workspace/studio/docs/export.md:5) "
    +"[Outside](/workspace/studio-other/data.py:7) [Hidden](.private/data.py:3) [Up](../data.py:7) "
    +"[Site](https://example.com/docs/source.py:4)\n\n```\ndocs/literal.md:5\n```";
  const board={id:"run",phase:"reviewed",mode:"ask",goal:"Review orders",coordinator:"PM",verifier:"QA",
    names:{PM:"PM",Dev:"Dev",QA:"QA"},summary,reason:"",version:"v1",posts:[],timeline:[]};
  await page.route("**/main-bot/overview*",r=>r.fulfill({json:{
    default_thread_id:"parent",project_id:"ui-review",conversation_id:"kanban-agent:ui-review",
    threads:[{thread_id:"parent",title:"Orders",has_team:true,bucket:"active"}],counts:{},child_activities:[],
  }}));
  await page.route("**/main-bot/threads/parent/team**",r=>r.fulfill({json:{members,swarms:[link]}}));
  await page.route("**/main-bot/channel-teams?**",r=>r.fulfill({json:{swarms:[{
    ...link,members:members.map(({turns,...m})=>({...m,history:turns})),boards:[board],
  }]}}));
  await page.route("**/main-bot/threads/*/review?*", r=>r.fulfill({json:{
    checkout_id:"primary",checkpoint_id:"",head:"1234567",workspace_tree:"tree",
    base_tree:"base",target_tree:"tree",tests:[],checks:[],turns:[],rows:[],files:[],file_count:0,
  }}));
  const reads:string[]=[];
  await page.route("**/main-bot/file?*", r=>{
    const path=new URL(r.request().url()).searchParams.get("path")!;
    reads.push(path);
    return r.fulfill({json:{path,content:"one\ntwo\nthree\nfour\nfive",truncated:false}});
  });
  await page.goto("/?project=ui-review&page=chat");
  const digest=id("swarm-digest");
  await id("team-review").click();
  await expect(digest.getByRole("button",{name:"docs/literal.md:5"})).toHaveCount(0);
  await expect(digest.getByRole("link",{name:"Site"})).toHaveAttribute("href",/https:\/\/example.com/);
  for(const label of ["Outside","Hidden","Up"]){
    await digest.getByRole("button",{name:label,exact:true}).click();
    await expect(digest.getByRole("alert")).toContainText("File unavailable");
  }
  expect(reads).toEqual([]);
  for(const [index,label] of ["docs/export.md:3","desk/queue.py:4–5","Source"].entries()){
    await digest.getByRole("button",{name:label,exact:true}).click();
    await expect(id("mb-file-reader").getByRole("button",{name:"Line "+(index+3),exact:true}))
      .toHaveAttribute("aria-pressed","true");
    expect(reads.at(-1)).toBe(index===1 ? "desk/queue.py" : "docs/export.md");
  }
  expect(page.context().pages()).toHaveLength(1);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
