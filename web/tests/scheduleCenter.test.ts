import { draft, executionWindow, label, matches, scheduleRule, statusOf, when } from "../src/components/automations/scheduleModel.js";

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
assert(!job.report && !draft("workflow", "UTC").report, "ordinary tasks do not inherit a report");
const report = draft("report", "UTC", { id: "weekly-review", name: "Weekly review", kind: "report", report: "weekly-review", version: "1" });
assert(report.report === "weekly-review" && !report.enabled && report.notify === "none", "reports are opt-in templates");
assert(report.mode === "cron" && report.cron === "0 17 * * 5", "weekly templates must not run hourly");
assert(scheduleRule(report, false) === "Fridays 17:00", "weekly template has a readable cadence");
const daily = draft("report", "UTC", { id: "daily-brief", kind: "report", report: "daily-brief", version: "1" });
assert(daily.mode === "cron" && daily.cron === "0 9 * * *" && !daily.enabled, "daily templates start paused at 09:00");
const monitor = draft("report", "UTC", { id: "project-monitor", kind: "report", report: "project-monitor", version: "1" });
assert(monitor.mode === "interval" && monitor.interval === 60 && !monitor.enabled, "monitor cadence is unchanged");
assert(statusOf(job) === "paused", "opt-in activation");
assert(statusOf({ ...job, mode: "manual" }) === "manual", "manual-only is distinct");
assert(statusOf({ ...job, error: "expired" }) === "invalid", "revocation wins");
assert(matches(" eVt-42 ", "Weekly", "evt-42"), "filter by trace ID");
assert(label("needs_owner", true) === "需核对", "ambiguous outcomes require owner review");
assert(scheduleRule({ ...job, mode: "cron", cron: "0 9 * * 1-5" }, true) === "周一至周五 09:00", "weekday summary");
assert(scheduleRule({ ...job, mode: "cron", cron: "4 3 1 * *" }, true) === "4 3 1 * *", "preserve other expressions");

const now = new Date(2026, 11, 15, 16, 35);
const lastWeek = executionWindow("7d", now);
assert(lastWeek.since === new Date(2026, 11, 9).toISOString(), "seven local calendar dates including today");
assert(lastWeek.until === new Date(2026, 11, 16).toISOString(), "tomorrow is exclusive");
assert(executionWindow("2026-12-15").since === executionWindow("today", now).since, "day uses local midnight");
assert(!executionWindow("").since && !executionWindow("custom").until, "no date restriction before selection");

const firstFold = when("2027-11-07T05:30:00Z", "America/New_York");
const secondFold = when("2027-11-07T06:30:00Z", "America/New_York");
assert(firstFold.includes("GMT-04:00") && secondFold.includes("GMT-05:00"),
  "Identify each occurrence of the repeated hour using the offset at that instant");
