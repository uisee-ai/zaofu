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
