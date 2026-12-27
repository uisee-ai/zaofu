import { ChevronDown, ChevronRight, Minus, Plus, Scan } from "lucide-react";
import { Fragment, useEffect, useRef } from "react";
import { duration, groups, time, tone, useLabels, type Interval } from "./model";

export function Zoom({ zoom, change }: { zoom: number; change: (value: number) => void }) {
  const l = useLabels();
  return (
    <div className="mo-controls">
      <button title={l("缩小", "Zoom out")} disabled={zoom <= 1} onClick={() => change(zoom / 2)}>
        <Minus />
      </button>
      <button title={l("适应画布", "Fit")} onClick={() => change(1)}>
        {zoom === 1 ? <Scan /> : zoom + "×"}
      </button>
      <button title={l("放大", "Zoom in")} disabled={zoom >= 16} onClick={() => change(zoom * 2)}>
        <Plus />
      </button>
    </div>
  );
}

export function TimeGrid({
  items,
  selected,
  choose,
  zoom,
  expanded,
  expand,
  waterfall = false,
  children,
}: {
  items: Interval[];
  selected?: Interval;
  choose: (item: Interval) => void;
  zoom: number;
  expanded: string[];
  expand: (id: string) => void;
  waterfall?: boolean;
  children?: React.ReactNode;
}) {
  const l = useLabels(),
    box = useRef<HTMLDivElement>(null);
  const rows = groups(items);
  const points = items.flatMap((a) => [a.start, a.end]).filter(Number.isFinite);
  const start = points.length ? points.reduce((x, y) => Math.min(x, y)) : 0;
  const end = points.length ? points.reduce((x, y) => Math.max(x, y)) : 0;
  const width = Math.max(end - start, 1);
  const pct = (v: number) => Math.min(99, Math.max(0, ((v - start) / width) * 98 + 1));
  const pos =
    selected && items.some((i) => i.id === selected.id)
      ? pct(Number.isFinite(selected.end) ? selected.end : selected.start)
      : NaN;
  const count = 6 * zoom;
  const ticks = Array.from({ length: count + 1 }, (_, n) => start + (width * n) / count);
  useEffect(() => {
    const el = box.current;
    const hit =
      el?.querySelector<HTMLElement>(".sub .mo-mark.active") ?? el?.querySelector<HTMLElement>(".mo-mark.active");
    if (!el || !hit) return;
    const a = el.getBoundingClientRect(),
      b = hit.getBoundingClientRect();
    if (b.top < a.top + 42 || b.bottom > a.bottom - 6) el.scrollTop += b.top - a.top - a.height / 2;
    const label = el.querySelector(".mo-label")?.clientWidth ?? 0;
    if (b.right > a.right || b.left < a.left + label) el.scrollLeft += b.left - a.left - (label + a.width) / 2;
  }, [selected?.id, zoom, items.length, expanded.join("|")]);
  const pin = Number.isFinite(pos) ? <i className="mo-pin" style={{ left: pos + "%" }} /> : null;
  function lane(list: Interval[]) {
    return (
      <div className="mo-lane" style={{ backgroundSize: 98 / count + "% 100%" }}>
        {pin}
        {list.map((item) => {
          const from = pct(item.start),
            to = pct(item.end),
            valid = item.end >= item.start;
          const text = `${item.task} · ${item.role} · ${item.status}  ${time(item.start)} → ${time(item.end)}  ${duration(item.end - item.start)} ${item.seq ? "#" + item.seq : ""}`;
          return (
            <button
              key={item.id}
              className={`mo-mark ${tone(item)} ${selected?.id === item.id ? "active" : ""} ${valid ? "" : "unknown"}`}
              title={text}
              aria-label={text}
              aria-pressed={selected?.id === item.id}
              onClick={() => choose(item)}
              style={{
                left: (Number.isFinite(from) ? from : Number.isFinite(to) ? to : 0) + "%",
                width: valid ? Math.max(to - from, 0) + "%" : 5,
              }}
            >
              {valid && to - from > 15 / zoom ? <span>{duration(item.end - item.start)}</span> : null}
            </button>
          );
        })}
      </div>
    );
  }
  return (
    <div className="mo-grid" ref={box} data-testid="execution-grid">
      <div
        className="mo-width"
        style={{
          width: `calc(var(--label) + (100% - var(--label)) * ${zoom})`,
          minWidth: `calc(var(--label) + ${zoom * 376}px)`,
        }}
      >
        <div className="mo-row mo-ruler">
          <div className="mo-label">
            {l("任务", "Tasks")} <small>{rows.length}</small>
          </div>
          <div className="mo-lane">
            {ticks.map((t, i) => (
              <small
                key={i}
                style={{
                  visibility: Number.isFinite(pos) && Math.abs(pos - pct(t)) < 9 / zoom ? "hidden" : "visible",
                  left: pct(t) + "%",
                  transform: `translateX(-${i === 0 ? 0 : i === count ? 100 : 50}%)`,
                }}
              >
                {width / count < 60000 ? time(t) : time(t, false, true)}
              </small>
            ))}
            {pin}
            {Number.isFinite(pos) && selected ? (
              <b style={{ left: pos + "%", transform: `translateX(-${pos < 10 ? 0 : pos > 90 ? 100 : 50}%)` }}>
                {time(Number.isFinite(selected.end) ? selected.end : selected.start)}
              </b>
            ) : null}
          </div>
        </div>
        {rows.map(([id, list]) => {
          const open = waterfall ? !expanded.includes(id) : expanded.includes(id);
          const fails = list.filter((s) => s.failed).length;
          const active = selected?.task === id;
          return (
            <Fragment key={id}>
              <div className={"mo-row" + (active ? " current" : "")}>
                <div className="mo-label">
                  <button aria-expanded={open} title={l("展开尝试", "Expand attempts")} onClick={() => expand(id)}>
                    {open ? <ChevronDown /> : <ChevronRight />}
                  </button>
                  <button className="mo-task" title={id} onClick={() => choose(list.at(-1)!)}>
                    {id}
                  </button>
                  {fails ? <small className="bad">{fails}×</small> : null}
                  <small>{list.length}</small>
                </div>
                {lane(list)}
              </div>
              {open
                ? list.map((a, n) => (
                    <div key={a.id} className={"mo-row sub" + (a.id === selected?.id ? " current" : "")}>
                      <div className="mo-label">
                        <button className="mo-task" title={a.role} onClick={() => choose(a)}>
                          <small>{String(n + 1).padStart(2, "0")}</small>
                          <i className={"mo-dot " + tone(a)} />
                          {a.role || "—"}
                        </button>
                        <small>{duration(a.end - a.start)}</small>
                      </div>
                      {lane([a])}
                    </div>
                  ))
                : null}
            </Fragment>
          );
        })}
      </div>
      {!rows.length ? <p className="mo-empty">{l("没有符合条件的区间", "No matching intervals")}</p> : null}
      {children}
    </div>
  );
}
