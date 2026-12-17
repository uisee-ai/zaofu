import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

test("select an order total, submit only chosen evidence to the original thread and recheck the repair", async ({ page }, info) => {
  const { errors, writes } = await installUiFixture(page);
  const binding = { checkout_id: "primary", service_id: "run-A" };
  const url = "http://127.0.0.1:9001/";
  const sent: Record<string, unknown>[] = [];
  let changed = false;
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "orders",
    counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/checkouts/primary/service?summary=1", route => route.fulfill({ json: {
    checkout_id: "primary", has_start: false, running: true, port: 9001,
  } }));
  await page.route("**/main-bot/checkouts/primary/service", (route) => route.fulfill({ json: {
    ...binding, url, head: "1234567", cwd: "/workspace/studio", source_digest: "version-one", port: 9001, pid: 121,
    ready: true, running: true, log: "", required: [], prepare: { command: "" }, start: { command: "node server.js" },
  } }));
  await page.route("**/main-bot/threads/orders/page-review", (route) => {
    const body = route.request().postDataJSON();
    if (body.action === "capture") return route.fulfill({ json: {
      ...binding, url, tree: "version-one", head: "1234567",
      entries: [{ text: "Total 10", target: "/output#total", fingerprint: "total", target_id: "target" }],
    } });
    sent.push(body);
    if (body.action === "prepare") return route.fulfill({ json: {
      key: "page-id", message: "Order total · Total 10 · " + body.expected, image: "",
    } });
    if (changed) return route.fulfill({ status: 409, json: { detail: "Select the element again." } });
    return route.fulfill({ json: {
      tree: "version-two", before: "Total 10", actual: "Total 21", expected: "Total 21", receipt: "observation-2",
      diff: { base_tree: "version-one", target_tree: "version-two", diff: "- count + price\n+ count * price" },
      checks: [{ id: "after", command: "node --test", status: "passed", stale: false },
        { id: "before", command: "node --test", status: "failed", stale: true }],
    } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const dialog = page.getByRole("dialog", { name: "Annotate page" });
  async function open() {
    await page.getByRole("button", { name: "Preview :9001" }).click();
    await page.getByRole("dialog", { name: "Worktree service" }).getByRole("button", { name: "Open", exact: true }).click();
    await expect(dialog.getByRole("button", { name: "Total 10" })).toBeVisible();
  }
  await open();
  const attach = dialog.getByRole("button", { name: "Attach to chat" });
  await expect(attach).toBeDisabled();
  await dialog.getByRole("button", { name: "Total 10" }).click();
  await dialog.getByLabel("Expected behavior").fill("Total 21");
  await dialog.getByLabel("Include page URL").uncheck();
  await page.screenshot({ path: info.outputPath("annotate.png") });
  await attach.click();
  await expect(dialog).not.toBeVisible();
  expect(sent).toMatchObject([{ ...binding, action: "prepare", include_url: false, include_image: false,
    target_id: "target", fingerprint: "total", tree: "version-one", head: "1234567" }]);
  await page.getByTestId("mb-send-btn").click();
  await expect.poll(() => writes.filter(row => row.path.endsWith("/chat-orchestrator")).length).toBe(1);
  const payload = writes.find(row => row.path.endsWith("/chat-orchestrator"))!.body.payload as Record<string, unknown>;
  expect(payload).toMatchObject({ checkout_id: "primary", thread_key: "orders",
    page_annotation: { key: "page-id", service_id: "run-A" } });
  expect(payload.message).toContain("Total 10 · Total 21");
  expect(payload.message).not.toContain(url);
  await open();
  const recheck = dialog.getByRole("button", { name: "Recheck last annotation" });
  await recheck.click();
  await expect(dialog).toContainText("count * price");
  await expect(dialog.locator(".mb-page-observation")).toContainText("Total 21");
  await expect(dialog).toContainText("passed");
  await expect(dialog).toContainText("failed Out of date");
  expect(sent.at(-1)).toEqual({ ...binding, key: "page-id", action: "recheck" });
  await page.screenshot({ path: info.outputPath("recheck.png") });
  changed = true;
  await recheck.click();
  await expect(dialog.getByRole("alert")).toContainText("Select the element again.");
  await expect(dialog).not.toContainText("passed");
  expect(errors).toEqual([]);
});
