import { draft, label, matches, scheduleRule, statusOf } from "../src/components/automations/scheduleModel.js";

function assert(value: unknown, message: string) {
  if (!value) throw new Error(message);
}

const existing = {
  id: "weekly-team",
  version: "2",
  kind: "prompt" as const,
  name: "Review",
  prompt: "Review the release",
  enabled: true,
  profile: "other-project",
  assets: ["private"],
  notify: "feishu",
  session: "fixed",
};
const job = draft("prompt", "Asia/Shanghai", existing);
assert(job.template === "weekly-team" && job.version === "2", "pin the selected version");
assert(job.enabled === false && job.notify === "none" && !job.profile && !job.assets?.length, "discard foreign grants");
assert(job.session === "fresh", "do not transfer a session");
assert(statusOf(job) === "paused", "opt-in activation");
assert(statusOf({ ...job, mode: "manual" }) === "manual", "manual-only is distinct");
assert(statusOf({ ...job, error: "expired" }) === "invalid", "revocation wins");
assert(matches(" eVt-42 ", "Weekly", "evt-42"), "filter by trace ID");
assert(label("needs_owner", true) === "需核对", "ambiguous outcomes require owner review");
assert(scheduleRule({ ...job, mode: "cron", cron: "0 9 * * 1-5" }, true) === "周一至周五 09:00", "weekday summary");
assert(scheduleRule({ ...job, mode: "cron", cron: "4 3 1 * *" }, true) === "4 3 1 * *", "preserve other expressions");
