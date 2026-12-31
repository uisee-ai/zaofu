// An authorization link may be rewritten by the router before the session API replies.
let pendingLaunchToken: string | null = null;
let localTokenEnabled = false;

export function captureDashboardLaunchToken(browser: Pick<Window, "location" | "history">): void {
  const fragment = new URLSearchParams(browser.location.hash.slice(1));
  if (!fragment.has("zf-action-token")) return;
  const token = fragment.get("zf-action-token") ?? "";
  pendingLaunchToken = /^[\x21-\x7e]+$/.test(token) ? token : null;
  fragment.delete("zf-action-token");
  const remaining = fragment.toString();
  browser.history.replaceState(browser.history.state, "",
    `${browser.location.pathname}${browser.location.search}${remaining ? `#${remaining}` : ""}`);
}

// The standalone sign-in document consumes this tab-local hint once. Never persist credentials here.
function rememberLocalSession(active: boolean): void {
  try {
    if (active) window.sessionStorage.setItem("zf.localSessionSeen", "1");
    else window.sessionStorage.removeItem("zf.localSessionSeen");
  } catch { /* Storage may be unavailable. Login still works without a return notice. */ }
}

export function returnToLocalSignIn(): void {
  rememberLocalSession(false);
  window.location.replace("/");
}

export function configureDashboardSession(storage: Storage, sessionMode: string, localAccount = false): void {
  rememberLocalSession(sessionMode === "local_account" || localAccount);
  localTokenEnabled = ["local_trusted", "remote_passcode", "token_required"].includes(sessionMode);
  if (sessionMode === "local_account" || sessionMode === "controller_session") storage.removeItem("zf.webActionToken");
  if (localTokenEnabled && pendingLaunchToken) storage.setItem("zf.webActionToken", pendingLaunchToken);
  pendingLaunchToken = null;
}

export function localWebActionToken(): string {
  return localTokenEnabled ? window.localStorage.getItem("zf.webActionToken")?.trim() ?? "" : "";
}

export function normalizeWebActionToken(value: string): string {
  let base = value.trim();
  if (
    base.length >= 2
    && ((base.startsWith('"') && base.endsWith('"'))
      || (base.startsWith("'") && base.endsWith("'"))
      || (base.startsWith("`") && base.endsWith("`")))
  ) {
    base = base.slice(1, -1).trim();
  }
  // Header values must be latin1 (ByteString). A token pasted from the masked
  // password field (• = U+2022) or carrying stray unicode would otherwise
  // crash fetch ("character ... greater than 255"). Keep only printable ASCII.
  let out = "";
  for (const ch of base) {
    const code = ch.charCodeAt(0);
    if (code >= 0x21 && code <= 0x7e) out += ch;
  }
  return out;
}

export function webActionAuthHeaders(): Record<string, string> {
  const token = normalizeWebActionToken(localWebActionToken());
  return token ? {
    "X-ZF-Web-Token": token,
    Authorization: `Bearer ${token}`,
  } : {};
}

/** A rejected session returns the user to the owning login flow, including writes from nested panels. */
export function watchDashboardLogin(managed: boolean): () => void {
  const original = window.fetch;
  let returningToLogin = false;
  window.fetch = async (...args) => {
    const response = await original.call(window, ...args);
    if (!returningToLogin && response.status === 401 && response.url && new URL(response.url).origin === window.location.origin
        && (response.headers.get("X-ZF-Login") === "required" || (managed && new URL(response.url).pathname.startsWith("/api/")))) {
      returningToLogin = true;
      if (!managed) rememberLocalSession(true);
      window.location.reload();
    }
    return response;
  };
  return () => { window.fetch = original; };
}
