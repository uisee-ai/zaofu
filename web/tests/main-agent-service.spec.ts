import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";
import type { ServiceStatus } from "../src/api/mainBotServiceClient";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

test("worktree commands require review, failed setup retries in place and only owned addresses can open", async ({ page }, info) => {
  const { errors } = await installUiFixture(page);
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "test-thread",
    counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  const state: ServiceStatus = {
    checkout_id: "linked", cwd: "/workspace/linked", head: "7654321", source_digest: "source-v1",
    ready: false, running: false, url: "", pid: null, port: null, service_id: "", log: "", required: [],
    prepare: { origin: "zf.yaml project.scripts.setup", command: "npm ci", digest: "setup-v1" },
    start: { origin: "package.json scripts.dev", command: "node server.js", digest: "start-v1" },
  };
  const actions: Record<string, string>[] = [];
  const fullReads: string[] = [];
  await page.route("**/main-bot/checkouts/*/service*", async (route) => {
    const request = route.request();
    const primary = request.url().includes("/primary/");
    if (new URL(request.url()).searchParams.get("summary") === "1") {
      return route.fulfill({ json: {
        checkout_id: primary ? "primary" : "linked", has_start: !primary,
        running: !primary && state.running, port: !primary && state.running ? state.port : null,
      } });
    }
    if (request.method() === "GET") fullReads.push(request.url());
    if (primary) {
      return route.fulfill({ json: { ...state, checkout_id: "primary", cwd: "/workspace/studio",
        start: { origin: "", command: "", digest: "absent" } } });
    }
    if (request.method() === "POST") {
      const body = request.postDataJSON();
      actions.push(body);
      if (body.action === "prepare" && actions.length === 1) {
        state.prepare = { ...state.prepare, command: "npm ci --offline", digest: "setup-v2" };
        return route.fulfill({ status: 409, json: { detail: "Missing dependency" } });
      }
      if (body.action === "prepare") state.ready = true;
      if (body.action === "start") Object.assign(state, {
        running: true, service_id: "run-B", pid: 124, port: 9001, log: "copy service on 9001",
      });
      if (body.action === "stop") Object.assign(state, { running: false, url: "" });
    }
    return route.fulfill({ json: state });
  });
  await page.goto("/?project=ui-review&page=chat");
  const bar = page.getByRole("group", { name: "Git workspace" });
  const trigger = bar.getByRole("button", { name: /^Preview/ });
  const panel = page.getByRole("dialog", { name: "Worktree service" });
  const button = (name: string) => panel.getByRole("button", { name, exact: true });
  await expect(bar.getByRole("button", { name: "Branch · main" })).toBeVisible();
  await expect(trigger).toHaveCount(0);
  expect(fullReads).toHaveLength(0);
  await bar.getByRole("button", { name: "Branch · main" }).click();
  await page.getByRole("menuitem", { name: "Manage worktrees" }).click();
  await page.getByRole("button", { name: "Worktree service" }).click();
  await expect(panel).toContainText("No launch command detected for this worktree.");
  await expect(panel).toContainText("The Dashboard stays available.");
  await expect(button("Start")).toBeDisabled();
  await button("Close service panel").click();
  await page.getByTestId("mb-composer-textarea").fill("Unsaved draft");
  await page.getByRole("combobox", { name: "Worktree" }).selectOption("linked");
  await trigger.click();
  await expect(panel).toContainText("/workspace/linked");
  await expect(panel).toContainText("Worktree created");
  await expect(button("Start")).toBeDisabled();
  await button("Prepare environment").click();
  await expect(panel).toContainText("npm ci");
  await expect(panel).toContainText("modify files");
  await button("Cancel").click();
  expect(actions).toHaveLength(0);
  await button("Prepare environment").click();
  await button("Run command").click();
  await expect(panel.getByRole("alert")).toContainText("Missing dependency");
  await button("Prepare environment").click();
  await expect(panel).toContainText("npm ci --offline");
  await button("Run command").click();
  await expect(panel).toContainText("Environment ready");
  await button("Start").click();
  await expect(panel).toContainText("node server.js");
  await expect(panel).toContainText("package.json scripts.dev");
  await panel.getByRole("checkbox").check();
  await page.screenshot({ path: info.outputPath("worktree-command.png") });
  await button("Run command").click();
  await expect(panel).toContainText("Address unconfirmed");
  await expect(trigger).toHaveText(":9001");
  await expect(button("Open")).toBeDisabled();
  await expect(button("Start")).toBeDisabled();
  state.url = "http://127.0.0.1:9001/";
  await button("Logs").click();
  await expect(panel).toContainText("copy service on 9001");
  await expect(panel).toContainText(state.url);
  await expect(panel).toContainText("PID 124");
  await expect(button("Open")).toBeEnabled();
  await page.screenshot({ path: info.outputPath("worktree-service.png") });
  await button("Stop").click();
  await expect(panel).toContainText("Service stopped");
  await expect(trigger).toHaveText("Preview");
  state.start = { ...state.start, command: "node new-server.js", digest: "start-v2" };
  await button("Refresh").click();
  await button("Start").click();
  await expect(panel).toContainText("node new-server.js");
  await button("Cancel").click();
  expect(actions.map(({ action, digest }) => [action, digest])).toEqual([
    ["prepare", "setup-v1"], ["prepare", "setup-v2"], ["start", "start-v1"], ["stop", ""],
  ]);
  expect(actions.at(-1)?.service_id).toBe("run-B");
  expect(actions.some((request) => "command" in request || "cwd" in request)).toBe(false);
  await expect(page.getByTestId("mb-composer-textarea")).toHaveValue("Unsaved draft");
  expect(errors).toEqual([]);
});
