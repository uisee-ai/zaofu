import { useEffect, useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import {
  forgetReceipt, pendingReceipts, receiptChanged, type PendingReceipt, type ReceiptResult,
} from "../../api/mainBotReceipts";
import { useUiPreferences } from "../../app/UiPreferences";

const labels = {
  send: "Message", dispatch: "Dispatch", queue: "Queue", steer: "Steer", start: "Workflow start", service: "Service start",
};
const notices = {
  unknown: "Result unknown. Inspect the execution history before starting another request.",
  pending: "Still processing. Check again later.",
  rejected: "Request declined. Review your input and submit again.",
  accepted: "Request accepted. Check the execution for its outcome.",
  queued: "Queue entry recorded. Check the next turn.",
  provider_received: "Delivered to the active turn. Verify the final output separately.",
};

export function useDeliveryReceipts(project: string, thread: string) {
  const [, update] = useState(0);
  const [checked, setChecked] = useState<Record<string, ReceiptResult>>({});
  const [checking, setChecking] = useState("");
  useEffect(() => {
    const refresh = () => update((value) => value + 1);
    window.addEventListener(receiptChanged, refresh);
    window.addEventListener("storage", refresh);
    return () => {
      window.removeEventListener(receiptChanged, refresh);
      window.removeEventListener("storage", refresh);
    };
  }, []);

  async function check(item: PendingReceipt) {
    if (checking) return;
    setChecking(item.id);
    let result: ReceiptResult = { status: "unknown" };
    try {
      const read = await mbFetch<ReceiptResult>(project, `/threads/${encodeURIComponent(thread)}/receipts/${item.id}`, {
        checkReceipt: true,
      });
      if (read.kind === item.kind && Object.hasOwn(notices, read.status)) result = read;
    } catch {
      // Losing read access or the connection is never evidence that a write failed.
    } finally {
      setChecked((prior) => ({ ...prior, [item.id]: result }));
      setChecking("");
    }
    return result;
  }

  return { items: pendingReceipts(project, thread), checked, checking, check };
}

export function MainBotReceipts({ state, dismiss, onConfirmed }: {
  state: ReturnType<typeof useDeliveryReceipts>;
  dismiss: (item: PendingReceipt) => void;
  onConfirmed: (item: PendingReceipt, result: ReceiptResult) => void;
}) {
  const { t } = useUiPreferences();
  if (!state.items.length) return null;
  return <section aria-label={t("Check results")} data-testid="mb-receipts">
    {state.items.map((item) => {
      const result = state.checked[item.id];
      const refs = result ? [...new Set([result.turn_id, result.queue_id, result.workflow_run_id, result.request_id,
        result.run_id, result.service_id, result.task_id, result.state].filter(Boolean))].join(" · ") : "";
      return <div key={item.id} className="mb-goal-banner mb-delivery-check" data-testid="mb-delivery-check">
        <strong>{t(labels[item.kind])}</strong>
        <span role="status">{result ? t(notices[result.status]) : t("Delivery unconfirmed. Check before resending.")}
          {refs && <> <code>{refs}</code></>}
        </span>
        <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={!!state.checking}
          onClick={async () => {
            const updated = await state.check(item);
            if (updated?.status === "accepted" || updated?.status === "provider_received" || updated?.status === "queued") onConfirmed(item, updated);
          }}>{t("Check results")}</button>
        {result && result.status !== "pending" && <button type="button" className="mb-btn-ghost mb-btn-sm"
          disabled={!!state.checking} onClick={() => { forgetReceipt(item); dismiss(item); }}>
          {t(result.status === "unknown" ? "Allow a new request" : "Done")}
        </button>}
      </div>;
    })}
  </section>;
}
