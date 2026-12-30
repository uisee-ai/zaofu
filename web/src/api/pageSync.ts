// Retain only bounded, in-memory copies of successfully read pages. Every
// refresh still goes through the server's normal access and projection logic.
type Page = Record<string, unknown>;
type Saved = { cursor: string; data: Page };
let generation = 0;
const pages = new Map<string, Saved>();
const supported = /^\/api\/projects\/[^/]+\/(snapshot\/board|tasks\/[^/]+|operator\/inbox|workflow-archive|workflow-requests(?:\/[^/]+)?)(?:\?.*)?$/;

export function clearPages(prefix: string) {
  generation++;
  for (const key of pages.keys()) if (key.startsWith(prefix)) pages.delete(key);
}

function object(value: unknown): value is Page {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

export function mergePage(base: Page, patch: unknown): Page | null {
  if (!object(patch) || !object(patch.changed) || !object(patch.lists) || !Array.isArray(patch.keep)) return null;
  const data = { ...patch.changed };
  for (const key of patch.keep) {
    if (typeof key !== "string" || !Object.hasOwn(base, key) || Object.hasOwn(data, key)) return null;
    data[key] = base[key];
  }
  for (const [key, order] of Object.entries(patch.lists)) {
    const prior = base[key];
    if (!Array.isArray(prior) || !Array.isArray(order) || Object.hasOwn(data, key)) return null;
    const rows = [];
    for (const entry of order) {
      if (object(entry)) rows.push(entry);
      else if (Number.isSafeInteger(entry) && entry >= 0 && object(prior[entry])) rows.push(prior[entry]);
      else return null;
    }
    data[key] = rows;
  }
  if (patch.times !== undefined) {
    if (!object(patch.times)) return null;
    for (const [key, stamps] of Object.entries(patch.times)) {
      const prior = base[key];
      if (!object(prior) || !object(stamps) || Object.hasOwn(data, key)
        || typeof stamps.generated_at !== "string" || typeof prior.generated_at !== "string") return null;
      const next: Page = { ...prior, generated_at: stamps.generated_at };
      for (const [field, dates] of Object.entries(stamps)) {
        if (field === "generated_at") continue;
        const rows = prior[field];
        if (!["operations", "workflow_operations"].includes(field) || !Array.isArray(dates)
          || !Array.isArray(rows) || dates.length !== rows.length
          || !dates.every((date, i) => typeof date === "string" && object(rows[i]) && typeof rows[i].generated_at === "string")) return null;
        next[field] = rows.map((row, i) => ({ ...row, generated_at: dates[i] }));
      }
      data[key] = next;
    }
  }
  return data;
}

export function pageRequest(path: string, reset: boolean) {
  const headers: Record<string, string> = { Accept: "application/json" };
  const since = generation;
  const enabled = supported.test(path);
  const prior = enabled && !reset ? pages.get(path) : undefined;
  if (enabled) headers["X-ZF-View"] = "v1";
  if (prior) headers["X-ZF-After"] = prior.cursor;
  return {
    headers,
    apply(response: Response, value: unknown): unknown {
      if (!enabled || !response.ok || response.status !== 200) return value;
      const cursor = response.headers.get("X-ZF-Cursor");
      const base = response.headers.get("X-ZF-Base");
      if (base) {
        if (!cursor || !prior || base !== prior.cursor) return null;
        value = mergePage(prior.data, value);
        if (!value) return null;
      }
      if (since === generation && cursor && object(value) && (reset || pages.get(path) === prior)) {
        if (pages.size >= 12 && !pages.has(path)) pages.delete(pages.keys().next().value!);
        pages.set(path, { cursor, data: structuredClone(value) });
      }
      return value;
    },
  };
}
