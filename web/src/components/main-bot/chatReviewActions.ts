import type { Dispatch, SetStateAction } from "react";
import { getWorkflowRequestDetail } from "../../api/client";
import { getMainBotThreadPrds, type MainBotThreadPrdList } from "../../api/mainBotClient";
import type { PrdQuote } from "../prd/prdReadingModel";
import { belongsToChat, type ChatWorkflowScope } from "./mainBotWorkflowModel";
import type { ComposerChip, ReviewBinding } from "./types";

function prdQuoteChip(label: string, title: string, revision: number, path: string,
  quote: PrdQuote | undefined, list: MainBotThreadPrdList | undefined) {
  const doc = list?.revisions.find(item => item.revision === revision);
  const digest = quote?.digest || doc?.artifact_digest;
  const source = path || doc?.artifact_ref || title;
  const heading = [label + " v" + revision, quote?.section].filter(Boolean).join(" · ");
  return {
    label: heading, detail: source,
    value: [heading + " (" + source + ")", digest,
      quote && [quote.view, quote.start + "–" + quote.end].join(" · "), quote?.text].filter(Boolean).join("\n"),
    binding: digest ? { revision: String(revision), digest } : undefined,
  };
}

// Quotes are context only. Re-read their sources even if this tab missed the change event.
export async function currentReviewQuotes(chips: ComposerChip[], scope: ChatWorkflowScope) {
  const docs = new Map<string, Promise<ReviewBinding | undefined>>();
  for (const { reviewBinding: ref } of chips) {
    if (!ref) continue;
    const request = ref.requestId || "";
    if (!docs.has(request)) {
      docs.set(request, request
        ? getWorkflowRequestDetail(request, scope.projectId, new AbortController().signal).then(detail =>
          detail.result.request_id === request && belongsToChat(detail.result.origin_binding, scope)
            ? { revision: String(detail.result.revision), digest: String(detail.result.proposal_digest) } : undefined)
        : getMainBotThreadPrds(scope.projectId, scope.threadId).then(list =>
          list.thread_id === scope.threadId && list.project_id === scope.projectId && list.latest && !list.latest.withdrawn
            ? { revision: String(list.latest.revision), digest: list.latest.artifact_digest } : undefined));
    }
    const current = await docs.get(request);
    if (current?.revision !== ref.revision || current.digest !== ref.digest) return false;
  }
  return true;
}

export function reviewComposer({scope, currentScope, list, setChips, label, close}: {
  scope: string;
  currentScope: {current: string};
  list?: MainBotThreadPrdList;
  setChips: Dispatch<SetStateAction<ComposerChip[]>>;
  label: string;
  close: () => void;
}) {
  function attachReview(name: string, value: string, binding?: ReviewBinding, detail?: string) {
    if (currentScope.current !== scope) return;
    setChips(prev => prev.some(chip => chip.attachmentScope === scope && chip.value === value)
      ? prev : [...prev, { id: crypto.randomUUID?.() || `quote-${Date.now()}-${prev.length}`, kind: "quote",
        attachmentScope: scope, reviewBinding: binding, label: name, detail, value }]);
    close();
  }
  function requestRevision(title: string, rev: number, sourcePath: string, quote?: PrdQuote) {
    const chip = prdQuoteChip(label, title, rev, sourcePath, quote, list);
    attachReview(chip.label, chip.value, chip.binding, chip.detail);
  }
  return { attachReview, requestRevision };
}
