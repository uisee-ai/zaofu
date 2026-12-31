import { useEffect, useState } from "react";
import { mbFetch, previewMainBotHtml, readMainBotFile, type FilePresentation } from "../../api/mainBotClient";
import type { ReviewLine, ReviewView } from "./reviewModel";
import { fileKind, type FileTab } from "./fileWorkspace";

type Snapshot = { content: string; blob: string };
type Review = ReviewView & {
  file_versions?: { path: string; before: Snapshot | null; after: Snapshot | null };
  file_preview?: FilePresentation & { path: string; blob: string };
  current_output?: string;
};
type Preview = {
  presentation?: FilePresentation;
  currentOnly?: boolean;
  hasMediaHistory?: boolean;
  source?: string;
  before?: Snapshot;
  after?: Snapshot;
  rows?: ReviewLine[];
  partial?: boolean;
  version?: string;
  base?: string;
  stale?: boolean;
  choose?: boolean;
  truncated?: boolean;
  error?: string;
};
const changed = "File changed or incomplete. Refresh and review it before previewing.";
const unavailable = "File unavailable in this workspace.";
const mediaError = "Unsupported or invalid media. Images and PDFs must be 8 MiB or smaller.";

function validMedia(kind: string, value?: string) {
  return !!value && (kind === "pdf" ? value.startsWith("data:application/pdf;base64,")
    : /^data:image\/(png|jpeg|webp|gif|svg\+xml);base64,/.test(value));
}

async function sameBlob(source: string, blob: string, versions?: string[]) {
  if (versions) return versions.includes(blob);
  if (!crypto.subtle) return false;
  const bytes = new TextEncoder().encode(source);
  const header = new TextEncoder().encode("blob " + bytes.length + "\0");
  const input = new Uint8Array(header.length + bytes.length);
  input.set(header);
  input.set(bytes, header.length);
  const digest = await crypto.subtle.digest(blob.length === 64 ? "SHA-256" : "SHA-1", input);
  return Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("") === blob;
}

function errorText(error: unknown) {
  const status = (error as {status?: number})?.status;
  if (status === 401 || status === 403) return "Preview requires workspace access.";
  if (status === 400) return "Preview rejected by policy. Check the file size and viewport units.";
  if (status === 409) return changed;
  return unavailable;
}

async function load(project: string, thread: string, checkout: string, target: FileTab, signal: AbortSignal) {
  const { comparison = "", path, tree, blob, versionChoice } = target;
  const kind = fileKind(path);
  const page = kind === "html";
  const media = kind === "image" || kind === "pdf";
  const result: Preview = {};
  const bound = !!(comparison || tree || blob);
  if ((bound || versionChoice) && (!thread || !checkout)) return { error: unavailable };
  // Only an explicit choice may replace a saved version with a fresh checkout read.
  let expected: string | undefined;
  if (thread && checkout && versionChoice !== "latest") {
    const query = new URLSearchParams({ checkout_id: checkout, file_path: path });
    if (comparison.startsWith("check:")) query.set("check_id", comparison.slice(6));
    else if (comparison) query.set("checkpoint_id", comparison);
    const view = await mbFetch<Review>(project, "/threads/" + encodeURIComponent(thread) + "/review?" + query,
      { signal }).catch(err => {
        // A plain file browser is also available without Git review.
        if (bound || signal.aborted) throw err;
        return null;
      });
    if (view) {
      const selection = view.check_id ? "check:" + view.check_id : view.checkpoint_id;
      if (view.checkout_id !== checkout || selection !== comparison || (tree && tree !== view.target_tree)) {
        return { error: changed };
      }
      const file = view.files?.find(f => f.path === path);
      const versions = view.file_versions;
      const presentation = view.file_preview;
      if ((versions && versions.path !== path) || (blob && file?.preview_blob !== blob)) return { error: changed };
      if (presentation && (presentation.path !== path || !presentation.blob ||
          presentation.blob !== file?.preview_blob)) return { error: changed };
      if (!file && !tree && !blob && comparison && !versionChoice && view.current_output === path) {
        return { choose: true, currentOnly: true };
      }
      if (file) {
        result.before = versions?.before ?? undefined;
        result.after = versions?.after ?? undefined;
        result.rows = view.rows?.filter(row => row.file === path && row.kind !== "header") ?? [];
        result.partial = view.truncated;
        result.stale = view.stale;
        result.version = view.target_tree;
        result.base = view.base_tree;
      }
      if (bound && file) {
        const saved = result.after;
        expected = file.preview_blob;
        if (media) {
          if (!expected || !validMedia(kind, presentation?.media)) return { ...result, error: mediaError };
          if (view.stale && !versionChoice) return { ...result, hasMediaHistory: true, choose: true };
          return { ...result, presentation };
        }
        if (saved && (!saved.blob || typeof saved.content !== "string" || saved.content.includes("\0")
          || (expected && saved.blob !== expected))) return { error: changed };
        if (page && !expected) return { ...result, error: changed };
        if (versionChoice === "history") {
          // The server reads the exact regular Git blob. Recheck its bytes where Web Crypto is available.
          if (!saved || (page && !saved.content.trim()) ||
            (expected && crypto.subtle && !await sameBlob(saved.content, expected))) return { error: unavailable };
          return { ...result, source: saved.content, presentation };
        }
        if (view.stale) {
          result.choose = true;
          if (page) return result;
        }
        if (!page) return saved ? { ...result, source: saved.content } : { ...result, error: unavailable };
        result.presentation = presentation;
      } else if (tree || versionChoice === "history" || (comparison && (page || media || view.stale))) {
        return { error: changed };
      }
    }
  }
  if (signal.aborted) return {};
  try {
    const file = await readMainBotFile(project, path, checkout);
    if (media) {
      if (file.path !== path || file.truncated !== false || !validMedia(kind, file.preview?.media)) {
        return { error: mediaError };
      }
      return { ...result, presentation: file.preview };
    }
    if (file.path !== path || typeof file.content !== "string" || file.content.includes("\0")
      || (page && (file.truncated !== false || !file.content.trim() || file.preview_blobs?.length === 0))) {
      return { ...result, error: changed };
    }
    if (expected && !await sameBlob(file.content, expected, file.preview_blobs)) {
      return { ...result, choose: true };
    }
    if (expected && result.presentation?.html !== file.preview?.html) {
      // A dependency may have changed since the review, even if the entry blob still matches.
      return { ...result, choose: true };
    }
    if (!expected && file.content !== result.after?.content) {
      result.version = undefined;
      if (result.after) result.stale = true;
    }
    return { ...result, source: file.content, presentation: file.preview, truncated: file.truncated };
  } catch (e) {
    return { ...result, error: errorText(e) };
  }
}

// Each opening is keyed by scope, file, comparison and revision in FileWorkspacePane.
export function useFilePreview(project: string, thread: string, checkout: string, tab: FileTab) {
  const [data, setData] = useState<Preview>();
  const [html, setHtml] = useState("");
  const [error, setError] = useState("");
  const [target] = useState(tab);
  useEffect(() => {
    const controller = new AbortController();
    // A tab can unmount during the same turn, including StrictMode's effect probe.
    queueMicrotask(() => {
      if (controller.signal.aborted) return;
      void load(project, thread, checkout, target, controller.signal)
        .then(result => { if (!controller.signal.aborted) setData(result); })
        .catch(e => { if (!controller.signal.aborted) setData({ error: errorText(e) }); });
    });
    return () => controller.abort();
  }, [project, thread, checkout, target]);

  const show = tab.mode === "preview" && fileKind(tab.path) === "html";
  useEffect(() => {
    if (!show || html || !data?.source || data.error || data.presentation?.error || data.choose) return;
    let active = true;
    void previewMainBotHtml(project, data.presentation?.html || data.source, "fixed").then(result => {
      if (!result.ok || !result.csp || !result.html) throw new Error();
      if (active) setHtml(result.html);
    }).catch(e => {
      if (active) setError(e?.status ? errorText(e) : "Could not open the sandboxed preview.");
    });
    return () => { active = false; };
  }, [project, show, data, html]);
  const policyError = show && data?.presentation?.error
    ? "A local asset is missing or blocked. Check the file paths or open a standalone HTML build." : "";
  return { data, html, error: data?.error || policyError || (show && !html ? error : "") };
}
