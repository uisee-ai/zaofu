import { beginDeliveryRead } from "../src/components/main-bot/deliveryReads.js";

function check(value: unknown, message: string): asserts value {
  if (!value) throw new Error(message);
}

const slot: {current: AbortController | undefined} = {current: undefined};
let errors = 0;
const fail = () => { errors += 1; };
const first = beginDeliveryRead(slot, "refresh", fail);
check(first, "first request must start");
for (let tick = 0; tick < 3; tick++) {
  check(!beginDeliveryRead(slot, "poll", fail), "a polling tick must leave the pending read alone");
}
check(!first.signal.aborted, "a slow delivery must be allowed to resolve");
first.finish();
const second = beginDeliveryRead(slot, "poll", fail);
check(second, "polling must resume on completion");
const explicit = beginDeliveryRead(slot, "refresh", fail);
check(explicit && second.signal.aborted, "fresh user or authorization scope must supersede a read");
second.finish();
check(!beginDeliveryRead(slot, "poll", fail), "a late finally must not clear a newer request");
slot.current?.abort();
check(explicit.signal.aborted, "scope cleanup must abort the active read");
const slow = beginDeliveryRead(slot, "poll", fail, 1);
check(slow, "cancelled scopes must release the slot");
await new Promise(resolve => setTimeout(resolve, 15));
check(slow.signal.aborted && errors === 1, "only a timeout must report a failed read");
const next = beginDeliveryRead(slot, "poll", fail);
check(next, "a timed-out read must not suppress later polls");
slow.finish();
check(slot.current?.signal === next.signal, "stale timeout cleanup must be harmless");
next.finish();
console.log("Delivery polling and cancellation checks passed");
