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
  await page.route("**/main-bot/channel-teams?**", r=>{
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
    return r.fulfill({json:{check:{status:"failed"}}});
  });
  await page.goto("/?project=ui-review&page=channels&channel=ch-search&thread=main&preview=swarm&swarm=bound");
  const byId=(id:string)=>page.getByTestId(id);
  await byId("swarm-board-open").click();
  await byId("board-goal").fill(board.goal);
  const mode = byId("swarm-board").getByRole("checkbox");
  await expect(mode).not.toBeChecked();
  await mode.check();
  await byId("board-files").fill("contacts.py");
  await byId("board-test").fill(check.path);
  await byId("board-start").click();
  await expect(byId("board-confirm-test")).toBeVisible();
  await expect(byId("swarm-board")).toContainText(check.tree);
  expect(requests).toEqual([expect.objectContaining({...scope,action:"swarm_board_start",mode:"execute",
    coordinator:"PM",verifier:"QA",goal:board.goal,confirmed:true,
    scopes:{Dev:{files:["contacts.py"],test:check.path}},previous:{PM:"seed-PM",QA:"seed-QA",Dev:"seed-Dev"}})]);
  expect(JSON.stringify(requests)).not.toContain("private message");
  await byId("board-confirm-test").click();
  await expect.poll(()=>requests.length).toBe(2);
  expect(requests[1]).toEqual({...check,confirmed:true});
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
