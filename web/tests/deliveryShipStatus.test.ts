import { deliveryShipStatus, deliveryVerdict } from "../src/components/delivery-trace/DeliveryTraceViewUtils.js";

const ready = { status: "ready" };
const shipped = { ...ready, shipped: true, ship_status: "completed" };
for (const [input, expected] of [
  [ready, "ready"],
  [{ ...ready, ship_status: "completed" }, "ready"],
  [shipped, "shipped"],
  [{ ...shipped, ship_status: "blocked" }, "blocked"],
  [{ ...shipped, ship_status: "conflict" }, "conflict"],
  [{ ...shipped, ship_status: "failed" }, "failed"],
] as const) {
  if (deliveryShipStatus(input) !== expected) throw new Error("Incorrect workflow delivery status");
}

for (const [status, ship, tone, label] of [
  ["done", ready, "info", "Tasks complete · Shipment unconfirmed"],
  ["done", shipped, "ok", "Shipped"],
  ["running", ready, "info", "Running"],
  ["done", { ...shipped, ship_status: "failed" }, "err", "Delivery blocked"],
] as const) {
  const result = deliveryVerdict(status, deliveryShipStatus(ship));
  if (result.tone !== tone || result.label !== label) throw new Error("Delivery verdict leaked task readiness");
}
