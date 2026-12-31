import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

for (const mode of ["new", "continue", "unsupported"] as const) {
  test(`chat terminal ${mode} is explicit and keeps the selected checkout`, async ({ page }) => {
    const { errors } = await installUiFixture(page);
    const starts: Record<string, unknown>[] = [];
    const native = mode !== "new";
    await page.route("**/webchat/runtime?*", route => {
      const query = new URL(route.request().url()).searchParams;
      return route.fulfill({ json: {
        project_id: "ui-review", conversation_id: query.get("conversation_id"), thread_id: query.get("thread_id"),
        checkout_id: query.get("checkout_id"), provider_sessions: native ? { "codex-headless": "current" } : {},
        turns: [], interactions: [], queue: [], threads: [], artifacts: [], messages: [], capabilities: {},
      } });
    });
    // Only exercise the session request and tab selection. No real CLI should be attached.
    await page.route("**/terminal-sessions/*/attachments", route => route.fulfill({ status: 403, json: {} }));
    const sessions = [{ session_id: "stale", title: "Previous terminal", project_id: "ui-review", state: "active",
      provider: "codex", cwd: "/workspace/studio", provider_session_id: "old",
      linked_binding_key: "main-bot:kanban:ui-review/primary", link_mode: "resume" }];
    await page.route("**/terminal-sessions", route => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON();
        starts.push(body);
        if (!native) {
          const session = { ...body, project_id: "ui-review", session_id: "new", state: "active", cwd: "/workspace/studio" };
          sessions.push(session);
          return route.fulfill({ json: { ok: true, session } });
        }
        return route.fulfill({ status: 409, json: { reason: "Terminal is busy" } });
      }
      return route.fulfill({ json: {
        enabled: true, capability: { available: true }, allowed_providers: ["claude-code", "codex"],
        providers: [{ id: "codex", available: true, native_resume_supported: mode !== "unsupported" }],
        sessions,
      } });
    });
    await page.goto("/?project=ui-review&page=chat");
    await expect(page.getByRole("combobox", { name: "Worktree" })).toHaveValue("primary");
    await expect(page.getByTestId("mb-continue-terminal-btn")).toBeHidden();
    await page.getByTestId("mb-header-more-btn").click();
    const button = page.getByTestId("mb-continue-terminal-btn");
    await expect(button).toContainText(native ? "Continue in Terminal" : "New terminal in this worktree");
    await button.click();
    if (mode === "unsupported") {
      await expect(page.getByText("This provider cannot resume the selected conversation.")).toBeVisible();
      expect(starts).toHaveLength(0);
    } else {
      if (native) await expect(page.getByText("Terminal is busy")).toBeVisible();
      else await expect(page.locator("#terminal-tab-new")).toHaveAttribute("aria-selected", "true");
      expect(starts).toHaveLength(1);
      expect(starts[0]).toMatchObject({
        provider: "codex", checkout_id: "primary", link_mode: native ? "resume" : "standalone", resume_native: native,
      });
      expect(starts[0].resume_provider_session_id).toBe(native ? "current" : undefined);
    }
    await expect(page.locator('[data-session-id="stale"].is-active')).toHaveCount(0);
    await page.getByRole("button", { name: "Close terminal dock" }).click();
    await page.getByRole("button", { name: "Toggle Terminal" }).click();
    await expect(page.getByRole("button", { name: "Close terminal dock" })).toBeVisible();
    expect(starts).toHaveLength(mode === "unsupported" ? 0 : 1);
    expect(errors).toEqual([]);
  });
}
