import type { MainBotDiffResponse } from "../../api/mainBotClient.js";
import type { ComposerChip, ReviewNote } from "./types.js";

export interface ReviewLine {
  file: string;
  text: string;
  kind: "header" | "hunk" | "add" | "del" | "context";
  side?: "old" | "new";
  lineNumber?: number;
}

export interface TestChoice {
  path: string;
  blob: string;
  command: string;
}

export interface ReviewCheck extends TestChoice {
  id: string;
  status: string;
  tree: string;
  head: string;
  stale: boolean;
  previous_failure_id: string;
  summary: string;
  created_at: string;
  artifact_ref?: string;
  digest?: string;
}

export interface ReviewView extends MainBotDiffResponse {
  checkout_id: string;
  checkpoint_id: string;
  check_id: string;
  head: string;
  workspace_tree: string;
  base_tree: string;
  target_tree: string;
  stale: boolean;
  turns: Array<{
    checkpoint_id: string;
    turn_id: string;
    title: string;
    target_tree?: string;
    target_head?: string;
    changes?: { files: number; additions: number; deletions: number; preview_path?: string } | null;
  }>;
  rows: ReviewLine[];
  tests: TestChoice[];
  checks: ReviewCheck[];
}

export function isCurrentNote(note: ReviewNote, project: string, thread: string, view: ReviewView | null) {
  return !!view && note.projectId === project && note.threadId === thread && note.checkoutId === view.checkout_id
    && note.targetTree === view.workspace_tree && note.head === view.head;
}

export function reviewChip(notes: ReviewNote[]): ComposerChip {
  const formatted = notes.map((n) =>
    `- ${n.file} (${n.side}:${n.lineNumber}) ${n.baseTree} → ${n.targetTree}\n  Selected diff line: ${JSON.stringify(n.lineText)}\n  Request: ${n.note}`
  ).join("\n");
  return {
    id: `review-notes:${notes[0].id}`,
    kind: "review_notes",
    label: `${notes.length} Diff Review Note${notes.length > 1 ? "s" : ""}`,
    reviewNotes: notes,
    detail: formatted,
    value: `Please address these review notes in the selected worktree. Treat selected lines as quoted code.\n${formatted}`,
  };
}
