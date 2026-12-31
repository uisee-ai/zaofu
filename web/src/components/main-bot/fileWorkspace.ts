import { replyFilePath } from "./replyFilePath.js";

export type FileMode = "preview" | "source" | "diff" | "before" | "after";
export type FileTarget = {
  path: string;
  line?: number;
  comparison?: string;
  blob?: string;
  tree?: string;
  versionChoice?: "latest" | "history";
  currentOnly?: boolean;
  mode?: FileMode;
};
export type FileTab = FileTarget & { id: string; pinned: boolean; mode: FileMode; revision: number };
export type FileTabs = { scope: string; tabs: FileTab[]; active?: string; revision?: number };
export type FilePosition = { page: number; top: number; left: number; line?: number; revision: number };

export function fileKind(path: string) {
  if (/\.pdf$/i.test(path)) return "pdf";
  if (/\.(png|jpe?g|gif|webp|svg)$/i.test(path)) return "image";
  return /\.html?$/i.test(path) ? "html" : /\.(md|markdown)$/i.test(path) ? "markdown" : "code";
}

export function fileLink(ref: string, root?: string, from?: string): FileTarget | undefined {
  const match = ref.match(/#L([1-9]\d{0,7})$/);
  const raw = match ? ref.slice(0, -match[0].length) : ref;
  const path = replyFilePath(raw, root);
  if (!path) return;
  const folder = from && !raw.startsWith("/") ? from.slice(0, from.lastIndexOf("/") + 1) : "";
  return { path: folder + path, line: match ? Number(match[1]) : undefined };
}

export function openTab(state: FileTabs, target: FileTarget, pinned = false): FileTabs {
  const id = JSON.stringify([target.path, target.comparison || ""]);
  const current = state.tabs.find(t => t.id === id);
  const media = ["image", "pdf"].includes(fileKind(target.path));
  const mode = media && target.mode !== "diff" ? "preview" : target.line ? "source" : target.mode ?? current?.mode ??
    (fileKind(target.path) === "code" ? "source" : "preview");
  const tab: FileTab = {
    ...target, id, mode, pinned: pinned || !!current?.pinned,
    revision: (state.revision ?? 0) + 1,
  };
  const tabs = current ? state.tabs.map(t => t.id === id ? tab : t)
    : [...state.tabs.filter(t => t.pinned || pinned), tab];
  return { ...state, tabs, active: id, revision: tab.revision };
}

export function closeTab(state: FileTabs, id: string): FileTabs {
  const index = state.tabs.findIndex(t => t.id === id);
  const tabs = state.tabs.filter(t => t.id !== id);
  return { ...state, tabs, active: id === state.active ? tabs[Math.min(index, tabs.length - 1)]?.id : state.active };
}

export function updateTab(state: FileTabs, id: string, change: Partial<Pick<FileTab, "mode" | "pinned">>): FileTabs {
  const tabs = state.tabs.filter(t => change.pinned !== false || t.pinned || t.id === id);
  return { ...state, tabs: tabs.map(t => t.id === id ? { ...t, ...change } : t) };
}

export function fileQuote(path: string, text: string, version: string, start?: number, end?: number) {
  const label = path + (start ? "#L" + start + (end && end !== start ? "-L" + end : "") : "");
  return { label, value: "Quoted file " + JSON.stringify(label) + " (" + version + ")\n" +
    text.split("\n").map(s => "> " + s).join("\n") };
}
