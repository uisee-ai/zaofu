import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

const unauthorized = {
  status: 403,
  json: { ok: false, status: "unauthorized", reason: "missing or invalid web action token/session" },
};

async function setup(page: Page, mode: string, restored = true) {
  const { errors } = await installUiFixture(page);
  const session = { mode, actions_enabled: ["local_account", "controller_session"].includes(mode) };
  const attempts: string[] = [];
  const created: string[] = [];
  const existing = { session_id: "existing", title: "Existing", project_id: "ui-review",
    state: "active", provider: "codex", cwd: "/workspace/studio", link_mode: "standalone" };
  let reads = 0;
  await page.route("**/api/web-session", route => {
    reads++;
    return route.fulfill({ json: session });
  });
  await page.route("**/terminal-sessions", route => {
    if (route.request().method() === "POST") {
      created.push(route.request().postDataJSON().checkout_id);
      return route.fulfill(unauthorized);
    }
    return route.fulfill({ json: {
      enabled: true, allow_takeover: true, capability: { available: true }, allowed_providers: ["codex"],
      providers: [{ id: "codex", available: true }], sessions: restored ? [existing] : [],
    } });
  });
  await page.route("**/terminal-sessions/*/attachments", route => {
    attempts.push(route.request().headers()["x-zf-web-token"] || "cookie");
    return route.fulfill(unauthorized);
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByTestId("mb-thread-header")).toBeVisible();
  return { session, attempts, created, errors, reads: () => reads,
    open: () => page.locator(".topbar-terminal-launch").click() };
}

test("locked legacy terminal waits for explicit authorization and can replace a rejected token", async ({ page }) => {
  const { attempts, created, errors, open } = await setup(page, "token_required");
  await open();
  const token = page.getByLabel("Action token", { exact: true });
  await expect(token).toBeVisible();
  expect(attempts).toEqual([]);
  await token.fill("  ••  ");
  await token.press("Enter");
  await expect(token).toHaveValue("");
  expect(attempts).toEqual([]);
  await token.fill("stale-fixture");
  await token.press("Enter");
  await expect(page.getByText("The action token was rejected. Enter a valid token.")).toBeVisible();
  expect(attempts).toEqual(["stale-fixture"]);
  expect(await page.evaluate(() => localStorage.getItem("zf.webActionToken"))).toBeNull();
  await token.fill("new-fixture");
  await token.press("Enter");
  await expect.poll(() => attempts.length).toBe(2);
  expect(attempts).toEqual(["stale-fixture", "new-fixture"]);
  expect(created).toEqual([]);
  expect(errors).toEqual([]);
});

test("local account mismatch offers a manual reconnect without leaking or prompting for a token", async ({ page }, info) => {
  await page.addInitScript(() => {
    localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language: "zh-CN" }));
    localStorage.setItem("zf.webActionToken", "stale-fixture");
  });
  const { attempts, created, reads, open, errors } = await setup(page, "local_account");
  await open();
  const retry = page.getByRole("button", { name: "重新连接", exact: true });
  await expect(retry).toBeEnabled();
  await expect(page.getByText(/终端未接受当前登录会话/)).toBeVisible();
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
  await expect(page.getByText(unauthorized.json.reason)).toHaveCount(0);
  expect(attempts).toEqual(["cookie"]);
  expect(reads()).toBeGreaterThan(1);
  await page.screenshot({ path: info.outputPath("account-terminal-reconnect.png") });
  await retry.click();
  await expect.poll(() => attempts.length).toBe(2);
  await expect(retry).toBeEnabled();
  expect(attempts).toEqual(["cookie", "cookie"]);
  expect(created).toEqual([]);
  expect(errors).toEqual([]);
});

test("a passcode unlock continues a pending Main Agent handoff only once", async ({ page }) => {
  const { session, attempts, created, errors } = await setup(page, "remote_passcode", false);
  await page.route("**/api/web-session/unlock", async route => {
    const ok = route.request().postDataJSON().passcode === "fixture";
    session.actions_enabled = ok;
    await route.fulfill({ status: ok ? 200 : 403, json: { ok, session, status: ok ? "unlocked" : "unauthorized" } });
  });
  await page.getByTestId("mb-header-more-btn").click();
  await page.getByTestId("mb-continue-terminal-btn").click();
  const input = page.getByLabel("Workspace passcode", { exact: true });
  await expect(input).toBeVisible();
  expect(created).toEqual([]);
  await input.fill("wrong");
  await input.press("Enter");
  await expect(page.getByText("Could not unlock the workspace. Check the passcode and try again.")).toBeVisible();
  expect(created).toEqual([]);
  await input.fill("fixture");
  await input.press("Enter");
  await expect.poll(() => created.length).toBe(1);
  const reconnect = page.getByRole("button", { name: "Reconnect", exact: true });
  await expect(reconnect).toBeEnabled();
  await reconnect.click();
  await expect(page.getByRole("button", { name: "New terminal", exact: true })).toBeVisible();
  expect(created).toEqual(["primary"]);
  expect(attempts).toEqual([]);
  expect(errors).toEqual([]);
});

test("read-only terminal does not offer credentials or request tickets", async ({ page }) => {
  const { attempts, created, open } = await setup(page, "read_only");
  await open();
  await expect(page.getByText("This workspace is read-only. Terminal access requires write permission.")).toBeVisible();
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
  await page.getByRole("button", { name: "Close terminal dock" }).click();
  expect(attempts).toEqual([]);
  expect(created).toEqual([]);
});

test("an unrelated 403 preserves the business error without resetting the session", async ({ page }) => {
  const { open, reads } = await setup(page, "controller_session");
  await page.route("**/terminal-sessions/*/attachments", route => route.fulfill({
    status: 403, json: { reason: "Project policy prevents control" },
  }));
  await open();
  await expect(page.getByText("Project policy prevents control")).toBeVisible();
  expect(reads()).toBe(1);
});

test("a revoked terminal WebSocket checks the login session and returns to the same page", async ({ page }) => {
  let expired = false;
  await page.routeWebSocket("**/terminal-sessions/*/control", socket => {
    expired = true;
    void socket.close({ code: 4401, reason: "expired" });
  });
  const { open } = await setup(page, "local_account");
  await page.route(url => url.pathname === "/", route => expired && route.request().isNavigationRequest()
    ? route.fulfill({ contentType: "text/html; charset=utf-8", body: "<h1>登录工作区</h1>" })
    : route.continue());
  await page.route("**/api/web-session", route => expired
    ? route.fulfill({ status: 401, headers: { "X-ZF-Login": "required" }, json: { error: "local_login_required" } })
    : route.fulfill({ json: { mode: "local_account", actions_enabled: true } }));
  await page.route("**/terminal-sessions/*/attachments", route => route.fulfill({
    json: { subprotocol: "zf-terminal-v1", ticket: "one-use-fixture" },
  }));
  await open();
  await expect(page.getByRole("heading", { name: "登录工作区" })).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem("zf.localSessionSeen"))).toBe("1");
  expect(new URL(page.url()).searchParams.get("project")).toBe("ui-review");
});

test("a failed session check never resends the rejected legacy token", async ({ page }) => {
  const { attempts, open } = await setup(page, "token_required");
  await page.route("**/api/web-session", route => route.fulfill({ status: 503, json: {} }), { times: 1 });
  await open();
  const input = page.getByLabel("Action token", { exact: true });
  await input.fill("expired-fixture");
  await input.press("Enter");
  await expect(page.getByText(/Could not verify your session/)).toBeVisible();
  await page.getByRole("button", { name: "Reconnect", exact: true }).click();
  await expect(input).toBeVisible();
  expect(attempts).toEqual(["expired-fixture"]);
});

for (const action of ["Observe", "Take over control"]) {
  test(`reconnect after ${action} retains the mode without replaying a takeover`, async ({ page }) => {
    const { open } = await setup(page, "local_account");
    const requests: string[] = [];
    await page.route(/terminal-sessions\/existing\/(attachments|takeover)$/, route => {
      const req = route.request();
      requests.push(new URL(req.url()).pathname.split("/").pop() + "/" + req.postDataJSON().mode);
      return route.fulfill(requests.length === 2 ? unauthorized : {
        status: 409, json: { reason: "Control already held" },
      });
    });
    await open();
    await expect(page.getByText("Control already held")).toBeVisible();
    await page.getByRole("button", { name: "Terminal actions" }).click();
    await page.getByRole(action === "Observe" ? "menuitemradio" : "menuitem", { name: action }).click();
    await page.getByRole("button", { name: "Reconnect", exact: true }).click();
    await expect(page.getByText("Control already held")).toBeVisible();
    expect(requests).toEqual(action === "Observe"
      ? ["attachments/control", "attachments/observe", "attachments/observe"]
      : ["attachments/control", "takeover/control", "attachments/control"]);
  });
}
