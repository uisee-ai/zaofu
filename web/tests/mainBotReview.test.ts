import { isCurrentNote, reviewChip, type ReviewView } from "../src/components/main-bot/reviewModel.js";
import { quoteChip, serializeComposerChips } from "../src/components/main-bot/turnProjection.js";
import type { ReviewNote } from "../src/components/main-bot/types.js";

const note: ReviewNote = {
  id: "line", createdAt: "2026-12-01", projectId: "p", threadId: "t", checkoutId: "A", checkpointId: "second",
  head: "head", baseTree: "old-tree", targetTree: "selected-tree", checkId: "", side: "old",
  file: "cart.ts", lineNumber: 10, lineText: "-old ten", note: "Please restore this guard.",
};
const view = { head: note.head, workspace_tree: note.targetTree, checkout_id: note.checkoutId } as ReviewView;
if (!isCurrentNote(note, "p", "t", view)) throw new Error("Should accept exact checkout and version");
for (const changed of [{ projectId: "other" }, { threadId: "other" }, { checkoutId: "B" }, { head: "new" }, { targetTree: "other" }]) {
  if (isCurrentNote({ ...note, ...changed }, "p", "t", view)) throw new Error("Stale note was accepted");
}
const other = { ...note, id: "next", lineNumber: 11, lineText: "-old eleven" };
const chip = reviewChip([note, other]);
const { composedMessage } = serializeComposerChips("", [chip]);
for (const token of ["cart.ts (old:10)", "cart.ts (old:11)", note.lineText, other.lineText, note.baseTree, note.targetTree, note.note]) {
  if (!composedMessage.includes(token)) throw new Error(`Missing review context ${token}`);
}
if (chip.reviewNotes?.[1] !== other) throw new Error("Lost structured review anchors");

for (const [source, label] of [["work-item", "Work item"], ["term-quote", "Terminal quote"]] as const) {
  const text = source.repeat(20);
  const quote = quoteChip(source, "project/thread", label, text);
  if (!quote.id.startsWith(source + ":") || quote.kind !== "quote" || quote.label !== label
    || quote.attachmentScope !== "project/thread" || quote.detail !== text.slice(0, 120)) {
    throw new Error("Lost quote metadata for " + source);
  }
  if (serializeComposerChips("Discuss", [quote]).composedMessage !== "Discuss\n\n" + text) {
    throw new Error("Truncated the quoted text for " + source);
  }
}
console.log("mainBotReview.test.ts OK");
