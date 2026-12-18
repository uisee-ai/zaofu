import { deliveryShipStatus } from "../src/components/delivery-trace/DeliveryTraceViewUtils.js";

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
