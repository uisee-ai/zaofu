import { useEffect, useState } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import { Drawer } from "./ScheduleDrawer";
import "./schedule-follow.css";
import { label, scheduleApi, when } from "./scheduleModel";

type Notice = { occurrence: string; name: string; status: string; finished_at: string; delivery_event_id: string };
type Feed = { notices: Notice[]; total: number };

export function ScheduleNotices({ project }: { project: string }) {
  const zh = useUiPreferences().language === "zh-CN";
  const [open, setOpen] = useState(false);
  const [feed, setFeed] = useState<Feed | null>();
  const title = zh ? "自动化通知" : "Automations";

  useEffect(() => {
    if (!open) return;
    let live = true;
    const query = new URLSearchParams({ notices: "true" });
    void scheduleApi<Feed>(project, undefined, "", query)
      .then(data => { if (live) setFeed(Array.isArray(data.notices) ? data : null); })
      .catch(() => { if (live) setFeed(null); });
    return () => { live = false; };
  }, [open, project]);

  return <>
    <button type="button" aria-haspopup="dialog" onClick={() => { setFeed(undefined); setOpen(true); }}>
      {title}
    </button>
    {open && (
      <Drawer name={zh ? "自动化通知" : "Automation notifications"} close={() => setOpen(false)}>
        <div className="sc-editor">
          {feed === undefined && <p role="status">{zh ? "正在加载…" : "Loading…"}</p>}
          {feed === null && <p role="alert">{zh ? "无法读取通知，请核对项目权限后重试。" : "Cannot load notifications. Check project access and try again."}</p>}
          {feed?.total === 0 && <p>{zh ? "暂无自动化通知" : "No automation notifications yet"}</p>}
          {!!feed?.total && <small>{zh ? "最近收到" : "Most recent"} · {feed.notices.length} / {feed.total}</small>}
          {feed?.notices.map(n => (
            <div className="sc-handoff" key={n.delivery_event_id}>
              <div className="sc-links">
                <strong>{n.name}</strong>
                <span>{label(n.status, zh)} · {when(n.finished_at)}</span>
                <small>{zh ? "投递回执" : "Notification receipt"} · {n.delivery_event_id}</small>
                <a href={"?" + new URLSearchParams({ project, page: "automations", occurrence: n.occurrence })}>
                  {zh ? "查看本次执行" : "View execution"} →
                </a>
              </div>
            </div>
          ))}
        </div>
      </Drawer>
    )}
  </>;
}
