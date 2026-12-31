import { useUiPreferences } from "../../app/UiPreferences";
// RUN PULSE band on Overview — overview-pulse.v1 run_pulse liveness strip.
// Null/missing values render as a muted "—": no-data is never shown as 0.
import type { RunPulse } from "../../api/types";
import { sparkline } from "./MetricsStrip";

const LAST_EVENT_WARN_SECONDS = 180;
const RESPAWN_CRIT_STREAK = 3;
const DEFAULT_BUCKET_SECONDS = 300;

function fmtAge(value: number | null | undefined): string | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  if (value < 60) return `${Math.round(value)}s`;
  if (value < 3600) return `${Math.round(value / 60)}m`;
  return `${Math.round(value / 3600)}h`;
}

function PulseItem({ label, value, tone, hint }: {
  label: string;
  value: string | null;
  tone?: "warn" | "crit";
  hint?: string;
}) {
  return (
    <span className="pulse-band-item" title={hint}>
      <span className="muted">{label}</span>
      {value == null ? (
        <strong className="mono pulse-no-data">—</strong>
      ) : (
        <strong className={`mono${tone ? ` is-${tone}` : ""}`}>{value}</strong>
      )}
    </span>
  );
}

export function PulseBand({ pulse }: { pulse: RunPulse | null | undefined }) {
  const { t: uiText } = useUiPreferences();
  if (!pulse) {
    return (
      <section className="pulse-band-section" data-testid="overview-pulse-band">
        <div className="pulse-band is-empty">
          <span className="pulse-band-label section-title">{uiText("RUN PULSE")}</span>
          <span className="muted">{uiText("no data")}</span>
        </div>
      </section>
    );
  }

  const lastAgeSeconds = pulse.last_event_age_seconds;
  const lastAge = fmtAge(lastAgeSeconds);
  const lastWarn = typeof lastAgeSeconds === "number" && lastAgeSeconds > LAST_EVENT_WARN_SECONDS;

  const loopStatus = typeof pulse.loop?.status === "string" && pulse.loop.status ? pulse.loop.status : null;
  const loopAge = fmtAge(pulse.loop?.age_seconds);
  const loopWarn = loopStatus === "stale" || loopStatus === "not_running";

  const buckets = Array.isArray(pulse.events_per_bucket) ? pulse.events_per_bucket : [];
  const bucketSeconds = typeof pulse.bucket_seconds === "number" && pulse.bucket_seconds > 0
    ? pulse.bucket_seconds
    : DEFAULT_BUCKET_SECONDS;
  const latestBucket = buckets.length ? buckets[buckets.length - 1] : null;
  const hasBucketEvents = buckets.some((count) => typeof count === "number" && count > 0);
  const perMinute = typeof latestBucket === "number"
    ? (latestBucket / (bucketSeconds / 60)).toFixed(1)
    : null;
  const eventRateLabel = perMinute === "0.0" ? "idle" : perMinute;

  const streak = typeof pulse.respawn_failed_streak === "number" ? pulse.respawn_failed_streak : null;
  const cooldown = pulse.respawn_cooldown_instances ?? [];

  const sessions = pulse.sessions;
  const sessActive = typeof sessions?.active === "number" ? sessions.active : null;
  const sessStale = typeof sessions?.stale === "number" ? sessions.stale : 0;
  const sessHint = sessions?.by_backend && Object.keys(sessions.by_backend).length
    ? Object.entries(sessions.by_backend).map(([k, v]) => `${k} ${v}`).join(" · ")
    : undefined;

  return (
    <section className="pulse-band-section" data-testid="overview-pulse-band">
      <div className="pulse-band">
        <span className="pulse-band-label section-title">{uiText("RUN PULSE")}</span>
        <PulseItem label={uiText("last event")} tone={lastWarn ? "warn" : undefined} value={lastAge} />
        <PulseItem
          label={uiText("loop")}
          tone={loopWarn ? "warn" : undefined}
          value={loopStatus ? `${loopStatus === "not_running" ? uiText("Not running") : loopStatus}${loopAge ? ` · ${loopAge}` : ""}` : null}
        />
        <span className="pulse-band-item" title={`per-bucket counts, ${Math.round(bucketSeconds / 60)}m buckets, old → new`}>
          <span className="muted">{uiText("events/min")}</span>
          {perMinute == null ? (
            <strong className="mono pulse-no-data">—</strong>
          ) : !hasBucketEvents ? (
            <strong className="mono pulse-no-data">{uiText("idle")}</strong>
          ) : (
            <>
              {eventRateLabel === "idle" ? null : <span className="mono pulse-sparkline">{sparkline(buckets)}</span>}
              <strong className="mono">{eventRateLabel}</strong>
            </>
          )}
        </span>
        <PulseItem
          hint={cooldown.length ? `cooldown: ${cooldown.join(", ")}` : undefined}
          label={uiText("respawn streak")}
          tone={streak != null && streak >= RESPAWN_CRIT_STREAK ? "crit" : undefined}
          value={streak == null ? null : `${streak}${cooldown.length ? ` · ${cooldown.length} cooldown` : ""}`}
        />
        <PulseItem
          hint={sessHint}
          label={uiText("sessions")}
          tone={sessStale > 0 ? "warn" : undefined}
          value={sessActive == null ? null : uiText("{count} active").replace("{count}", String(sessActive)) + (sessStale > 0 ? ` · ${uiText("{count} stale").replace("{count}", String(sessStale))}` : "")}
        />
        <PulseItem label={uiText("source")} value={pulse.versions?.source_revision?.slice(0, 8) || null} />
        <PulseItem
          label={uiText("last loaded")}
          value={pulse.versions?.loaded_revision?.slice(0, 8) || null}
          tone={pulse.versions?.comparison === "different" ? "warn" : undefined}
          hint={pulse.versions?.comparison === "different"
            ? "The startup receipt differs from this checkout. Updating source does not reload running workers."
            : "Last startup receipt; matching revisions do not prove current worker code or uncommitted changes."}
        />
        <PulseItem label={uiText("task adoption")}
          value={pulse.versions?.task_adoption
            ? uiText("CLI observed {observed}/{total}").replace("{observed}", String(pulse.versions.task_adoption.observed)).replace("{total}", String(pulse.versions.task_adoption.active))
            : uiText("Unverified")}
          tone={pulse.versions?.task_adoption?.tasks.some(task => task.comparison === "different") ? "warn" : undefined}
          hint="Authenticated CLI observations for current task dispatches; this does not prove provider adoption or a clean checkout." />
      </div>
    </section>
  );
}
