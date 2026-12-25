import { resolvedLanguage, type UiPreferences } from "../../lib/uiPreferences.js";

// Keep the axis, playback and individual records in the same workspace time zone.
export function loopClock(preferences: UiPreferences) {
  const timeZone = preferences.timeZone === "system" ? undefined : preferences.timeZone;
  const day = new Intl.DateTimeFormat("sv-SE", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" });
  const options = { timeZone, hour: "2-digit", minute: "2-digit", hourCycle: preferences.hourCycle } as const;
  const minutes = new Intl.DateTimeFormat(resolvedLanguage(preferences), options);
  const seconds = new Intl.DateTimeFormat(resolvedLanguage(preferences), { ...options, second: "2-digit" });
  const zone = minutes.resolvedOptions().timeZone;
  return {
    zone, day: day.format, short: minutes.format, full: seconds.format,
    reading: (value: string) => Number.isFinite(Date.parse(value)) ? seconds.format(Date.parse(value)) : "",
  };
}
