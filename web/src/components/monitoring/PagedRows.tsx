import { useState, type ReactNode } from "react";
import { useLabels, type Interval } from "./model";

const size = 40;

export function PagedRows({
  items,
  target,
  render,
}: {
  items: Interval[];
  target?: string;
  render: (item: Interval, index: number) => ReactNode;
}) {
  const l = useLabels();
  const [manual, setPage] = useState<{ target?: string; page: number }>();
  const focus = Math.max(
    0,
    items.findIndex((i) => i.id === target),
  );
  const last = Math.max(0, Math.ceil(items.length / size) - 1);
  const page = manual && manual.target === target ? Math.min(last, manual.page) : Math.floor(focus / size);
  const offset = page * size;
  return (
    <>
      {last > 0 ? (
        <div className="mo-pager">
          <button disabled={page === 0} onClick={() => setPage({ target, page: page - 1 })}>
            {l("上一页", "Previous page")}
          </button>
          <small>
            {offset + 1}–{Math.min(offset + size, items.length)} / {items.length}
          </small>
          <button disabled={page === last} onClick={() => setPage({ target, page: page + 1 })}>
            {l("下一页", "Next page")}
          </button>
        </div>
      ) : null}
      {items.slice(offset, offset + size).map((a, n) => render(a, offset + n))}
    </>
  );
}
