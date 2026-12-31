import type { PromptStashEntry } from "./types";

const STASH_STORAGE_KEY = "zf.mainBot.promptStash.v1";

export function loadStashes(projectId: string): PromptStashEntry[] {
  try {
    const raw = window.localStorage.getItem(`${STASH_STORAGE_KEY}:${projectId}`);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function saveStashesSync(projectId: string, list: PromptStashEntry[]): boolean {
  try {
    const key = `${STASH_STORAGE_KEY}:${projectId}`;
    const serialized = JSON.stringify(list);
    window.localStorage.setItem(key, serialized);
    return window.localStorage.getItem(key) === serialized;
  } catch {
    return false;
  }
}
