import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test("a chat shows only its latest pending PRD and approves the exact reviewed version", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  const project_id = "ui-review";
  const conversation_id = "kanban-agent:ui-review";
  const approvals: Record<string, unknown>[] = [];
  let published = 0;
  let stale = false;
  const summary = (revision: number) => ({
    revision, title: "Cart totals " + revision, source_path: "docs/prd/cart.md",
    artifact_ref: "cart-" + revision, artifact_digest: "sha256:cart-" + revision,
    approval_state: revision !== published ? "superseded" : approvals.length ? "approved" : "draft",
  });
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id, conversation_id, default_thread_id: "other", counts: {}, child_activities: [], git_hooks: {},
    threads: [{ thread_id: "other", title: "Other", bucket: "active" },
      { thread_id: "orders", title: "Orders", bucket: "active" }],
  } }));
  await page.route("**/main-bot/threads/*/prd", route => {
    const thread_id = new URL(route.request().url()).pathname.split("/").at(-2);
    const latest_revision = thread_id === "orders" ? published : 0;
    const latest = latest_revision ? summary(latest_revision) : null;
    return route.fulfill({ json: {
      project_id, thread_id, latest_revision, latest, approval_state: latest?.approval_state ?? "none",
      revisions: Array.from({ length: latest_revision }, (_, i) => summary(i + 1)),
      detected_prd_files: [{ title: "Unrelated draft", path: "docs/prd/other.md" }],
    } });
  });
  await page.route("**/main-bot/threads/orders/prd/publish", route =>
    route.fulfill({ json: { ok: true, ...summary(++published) } }));
  await page.route("**/main-bot/threads/orders/prd/preview?*", route => {
    const revision = Number(new URL(route.request().url()).searchParams.get("revision"));
    return route.fulfill({ json: {
      project_id, thread_id: "orders", latest_revision: published, ...summary(revision),
      ...(stale ? { artifact_digest: "foreign" } : {}), markdown: "# Cart totals\n\nCheck line items.",
    } });
  });
  await page.route("**/main-bot/threads/orders/prd/approve", route => {
    approvals.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, ...summary(published), status: "approved",
      approval_event_id: "approved-2", task_id: "T-2", matched_routes: ["delivery:prd"],
      workflow_preview: { route_id: "delivery:prd", objective: "Check cart totals" } } });
  });
  const previews: unknown[] = [];
  await page.route("**/main-bot/workflow-preview", route => {
    previews.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, project_id, task_id: "T-2", route: { route_id: "delivery:prd" },
      objective: "Check cart totals", preview_mode: "static_route", can_prepare_request: true,
      preflight: "ready", task_contract_digest: "cart-task", acceptance: ["7 × 3 = 21"] } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await page.getByTestId("mb-thread-item-orders").getByText("Orders").click();
  const card = page.getByTestId("mb-prd-review-card");
  await page.getByTestId("mb-header-more-btn").click();
  await page.getByTestId("mb-menu-prd").click();
  await expect(page.getByTestId("mb-prd-detected-files")).toContainText("Unrelated draft");
  await expect(card).toHaveCount(0);
  for (const revision of [1, 2]) {
    await page.getByTestId("mb-prd-new-draft-btn").click();
    await page.getByTestId("mb-prd-publish-form").locator("textarea").fill("# Cart totals " + revision);
    await page.getByTestId("mb-prd-publish-submit-btn").click();
    await expect(card).toHaveCount(1);
    await expect(card).toContainText("Cart totals " + revision);
  }
  await page.getByTestId("mb-toggle-right-btn").click();
  await page.getByTestId("mb-thread-item-other").getByText("Other").click();
  await expect(card).toHaveCount(0);
  await page.getByTestId("mb-thread-item-orders").getByText("Orders").click();
  await card.getByRole("button", { name: "Request changes" }).click();
  await expect(page.getByTestId("mb-composer-chips")).toContainText("v2");
  stale = true;
  await card.getByRole("button", { name: "Review requirements" }).click();
  const panel = page.getByTestId("mb-prd-panel");
  await expect(panel.getByRole("alert")).toContainText("PRD version changed");
  const approve = page.getByTestId("mb-prd-approve-btn");
  await expect(approve).toHaveCount(0);
  stale = false;
  await panel.getByRole("button", { name: "Refresh PRD list" }).click();
  await expect(approve).toBeEnabled();
  await panel.getByRole("combobox").selectOption("1");
  await expect(page.getByTestId("mb-prd-status-badge")).toContainText("v1");
  await expect(approve).toBeDisabled();
  await panel.getByRole("combobox").selectOption("2");
  await expect(approve).toBeEnabled();
  expect(approvals).toHaveLength(0);
  await approve.click();
  await expect(card).toHaveCount(0);
  expect(approvals).toEqual([{ revision: 2, artifact_ref: "cart-2", artifact_digest: "sha256:cart-2",
    conversation_id, auto_match_workflow: true }]);
  const plan = page.getByTestId("mb-matched-plan");
  await expect(plan).toBeVisible();
  expect(previews).toHaveLength(0);
  await plan.getByRole("button", { name: "Preview Workflow" }).click();
  await expect(page.getByTestId("mb-wf-review")).toContainText("7 × 3 = 21");
  await expect(page.getByTestId("mb-wf-prepare-graph-btn")).toBeEnabled();
  expect(previews).toEqual([{ route_id: "delivery:prd", task_id: "T-2", objective: "Check cart totals" }]);
  expect(errors).toEqual([]);
});
