import { useEffect, useMemo, useRef, useState } from "react";
import {
  Handle,
  BaseEdge,
  useStore,
  type EdgeProps,
  MiniMap,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useNodesInitialized,
  useReactFlow,
  getViewportForBounds,
  type Edge,
  type Node,
  type NodeProps,
  type Viewport,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  Check,
  Circle,
  CircleAlert,
  ChevronLeft,
  ChevronRight,
  LoaderCircle,
  Focus,
  History,
  ListFilter,
  Map as MapIcon,
  Minus,
  Plus,
  Scan,
  Search,
  X,
} from "lucide-react";
import {
  bad,
  done,
  placeTasks,
  short,
  statusText,
  type Dependencies,
  type Studio,
  type StudioTask,
  type Translator,
} from "./studioModel";
import { CARD_WIDTH, CARD_HEIGHT, routeEdges } from "./studioLayout";
import { duration } from "./workflowIndexModel";

export function Mark({ status }: { status: string }) {
  const running = status === "running" || status === "in_progress";
  const Icon = running ? LoaderCircle : done(status) ? Check : bad(status) ? CircleAlert : status === "cancelled" ? X : Circle;
  return (
    <i className="ws-mark" data-state={running ? "running" : done(status) ? "ok" : bad(status) || status === "cancelled" ? "bad" : "other"}>
      <Icon size={11} strokeWidth={2.7} />
    </i>
  );
}
type Card = Node<{ task: StudioTask; picked: boolean; faded: boolean; compact: boolean; label: string; select: () => void }, "task">;
function TaskCard({ data }: NodeProps<Card>) {
  const { task, picked, faded, select, compact, label } = data;
  const fails = task.tries.filter((a) => bad(a.status)).length;
  const durationLabel = task.end > task.start && task.start ? duration(Math.floor((task.end - task.start) / 1000)) : "";
  const time = durationLabel.replace(/m \d+s$/, "m");
  const description = [task.id, label, task.name].join(" · ");
  // Keep the full title in the inspector, tooltip and accessible name.
  const caption = task.name.replace(/^Plan rev \d+ (Repair|Assembly):\s+(?=\S)/i, "");
  return (
    <div className="ws-node" data-active={picked} data-dim={faded} data-compact={compact} data-bad={bad(task.status) || task.status === "cancelled"}>
      <Handle type="target" position={Position.Left} />
      <Handle type="target" id="rev-in" position={Position.Top} />
      <button type="button" aria-pressed={picked} onClick={select} title={description} aria-label={description} data-task={task.id}>
        <span>
          <Mark status={task.status} />
          <code>{short(task.id)}</code>
          {!compact && <small>
            {fails ? (
              <>
                <CircleAlert size={12} /> {fails}
              </>
            ) : (
              time
            )}
          </small>}
        </span>
        <strong>{caption}</strong>
      </button>
      <Handle type="source" position={Position.Right} />
      <Handle type="source" id="rev-out" position={Position.Bottom} />
    </div>
  );
}
// Fixed-size cards keep their ports when the controlled nodes are replaced
// on selection, zoom or a new evidence batch.
function cardPorts(w: number, h: number): Card["handles"] {
  return [
    { type: "source", position: Position.Right, x: w, y: h / 2, width: 0, height: 0 },
    { type: "target", position: Position.Left, x: 0, y: h / 2, width: 0, height: 0 },
    { type: "source", id: "rev-out", position: Position.Bottom, x: w / 2, y: h, width: 0, height: 0 },
    { type: "target", id: "rev-in", position: Position.Top, x: w / 2, y: 0, width: 0, height: 0 },
  ];
}
function Connection({ data, style }: EdgeProps) {
  return <BaseEdge path={String(data?.path)} style={style} interactionWidth={0} />;
}

const edgeTypes = { connection: Connection };
const types = { task: TaskCard };

function canvasLayout(columns: ReturnType<typeof placeTasks>, links: Dependencies, narrow: boolean) {
  const width = narrow ? 292 : CARD_WIDTH;
  const height = narrow ? 68 : CARD_HEIGHT;
  let depth = -1, group = -1;
  const placed = narrow ? columns.map(({ task, position }, i) => {
    if (depth !== position.x) group++;
    depth = position.x;
    return { task, position: { x: 0, y: i * (height + 12) + group * 12 } };
  }) : columns;
  const positions = new Map(placed.map(({ task, position }) => [task.id, position]));
  const route = routeEdges(columns);
  const wires: Edge[] = [];
  function connect(source: string, target: string, revision = false) {
    const a = positions.get(source), b = positions.get(target);
    if (!a || !b) return;
    // At phone widths, keep every wire outside the folded column of cards.
    const from = a.y + height / 2, to = b.y + height / 2, lane = revision ? 14 : 8;
    const path = narrow
      ? `M ${width} ${from} h ${lane} V ${b.y - 6} H ${-lane} V ${to} H 0`
      : route(source, target, revision);
    wires.push({
      id: [encodeURIComponent(source), encodeURIComponent(target), revision].join(":"),
      source, target, type: "connection", data: { path, revision },
      ...(revision && !narrow ? { sourceHandle: "rev-out", targetHandle: "rev-in" } : {}),
    });
  }
  for (const { task } of placed) {
    for (const from of links.up.get(task.id) || []) connect(from, task.id);
    for (const prior of task.supersedes) connect(prior, task.id, true);
  }
  const xs = placed.map(p => p.position.x), ys = placed.map(p => p.position.y);
  const x = Math.min(...xs), y = Math.min(...ys);
  const bounds = { x, y, width: Math.max(...xs) + width - x, height: Math.max(...ys) + height - y };
  const key = JSON.stringify([narrow, [...positions]]);
  return { placed, positions, wires, width, height, bounds, key, ports: cardPorts(width, height) };
}

// React Flow updates its transform on every pointer move. Only the numeric
// readout needs those intermediate zoom values.
function ZoomLabel() {
  return <>{useStore(store => Math.round(store.transform[2] * 100))}%</>;
}
function hasFailures(task: StudioTask) {
  return bad(task.status) || task.tries.some(attempt => bad(attempt.status));
}
export type CanvasState = { focus: boolean; early: boolean; filter: string; mini: boolean; viewport?: Viewport };
interface Props {
  model: Studio;
  links: Dependencies;
  current: StudioTask;
  pick: (id: string, reveal?: boolean) => void;
  t: Translator;
  state: CanvasState;
  change: (patch: Partial<CanvasState>) => void;
  canCompare: boolean;
}
export function StudioCanvas(props: Props) {
  return (
    <ReactFlowProvider>
      <Diagram {...props} />
    </ReactFlowProvider>
  );
}
function Diagram({ model, links, current, pick, state, change, canCompare, t }: Props) {
  const [menu, setMenu] = useState("");
  const [query, setQuery] = useState("");
  const list = useRef<HTMLDivElement>(null);
  const [cursor, setCursor] = useState(0);
  const [locate, setLocate] = useState(0);
  const { zoomIn, zoomOut, setCenter, getViewport, setViewport } = useReactFlow();
  const initialized = useNodesInitialized();
  const width = useStore(store => store.width), height = useStore(store => store.height);
  const narrow = width > 0 && width < 650;
  const compact = useStore(store => store.transform[2] < 0.68);
  const medium = useStore(store => store.transform[2] >= 0.68 && store.transform[2] < 0.9);
  const focusId = state.focus ? current.id : "";
  const layout = useMemo(() => canvasLayout(
    placeTasks(model.list, links, focusId, !!focusId), links, narrow,
  ), [model, links, focusId, narrow]);
  const { width: w, height: h, wires, placed, positions, bounds } = layout;
  const filtered = useMemo(() => model.list.filter(task => state.filter === "failed"
    ? hasFailures(task) : state.filter === "revised" && links.revisions.has(task.id)), [model, state.filter, links]);
  const matching = new Set(filtered.map(task => task.id));
  const failedCount = menu === "filter" ? model.list.filter(hasFailures).length : 0;
  const nodes: Card[] = placed.map(({ task, position }) => ({
    id: task.id, position, type: "task", width: w, height: h, handles: layout.ports,
    measured: { width: w, height: h },
    data: {
      task, picked: current.id === task.id, compact,
      label: statusText(task.status, t), select: () => pick(task.id),
      faded: !!state.filter && !matching.has(task.id),
    },
  }));
  const edges = useMemo(() => wires.map(edge => {
    const active = edge.source === current.id || edge.target === current.id;
    const revision = edge.data?.revision;
    return {
      ...edge, zIndex: active ? 1 : 0,
      style: {
        stroke: active ? "var(--ws-accent)" : revision ? "var(--ws-link)" : "var(--ws-wire)",
        strokeWidth: active ? 2.4 : 1.4,
        strokeDasharray: revision ? "4 4" : undefined,
        opacity: active ? 1 : narrow ? 0.18 : 0.52,
      },
    };
  }), [wires, current.id, narrow]);
  const revisions = wires.filter(e => e.data?.revision).length;
  const selected = positions.get(current.id);
  const lastLayout = useRef(state.viewport ? layout.key : "");
  const previousSize = useRef("");
  const anchor = useRef("");
  function center(zoom: number) {
    if (selected) void setCenter(selected.x + w / 2, selected.y + h / 2, { zoom });
  }
  function overview(readable = false) {
    anchor.current = "";
    const inset = 8;
    const view = getViewportForBounds(bounds, width, Math.max(1, height - inset * 2), 0.12, 1.14, 0.075);
    // Keep the selected card legible on long or folded graphs. Explicit fit
    // still gives an overview, and 1 returns to the current task at actual size.
    if (readable && (narrow || view.zoom < 0.46)) {
      center(narrow ? Math.min(1.06, width / (w + 44)) : 0.9);
    } else {
      void setViewport({ ...view, y: view.y + inset });
    }
  }
  useEffect(() => {
    if (!initialized || !width || !height || !selected) return;
    const size = [width, height].join(":");
    const resized = previousSize.current && previousSize.current !== size;
    previousSize.current = size;
    const changed = lastLayout.current !== layout.key;
    lastLayout.current = layout.key;
    // Opening the inspector or the match counter resizes the canvas after
    // selection. Keep that target centered through the resize observer pass.
    if (anchor.current === current.id && !state.focus) {
      center(narrow ? Math.min(1, width / (w + 44)) : 1);
    } else if (resized || changed) {
      overview(true);
    } else {
      const { x, y, zoom } = getViewport(), px = x + selected.x * zoom, py = y + selected.y * zoom;
      const clearance = 8;
      if (px < 0 || py < clearance || px + w * zoom > width || py + h * zoom > height - clearance) center(zoom);
    }
  }, [layout.key, current.id, initialized, width, height, locate]);
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (
        e.ctrlKey ||
        e.altKey ||
        e.metaKey ||
        e.isComposing ||
        document.querySelector('dialog[open], [aria-modal="true"]:not(dialog)')
      )
        return;
      if (e.key === "Escape" && menu) {
        setMenu("");
        return;
      }
      if ((e.target as HTMLElement).closest("input,select,textarea,[contenteditable]")) return;
      if (e.key === "/") {
        e.preventDefault();
        setMenu("find");
      }
      if (["0", "1", "+", "=", "-", "z", "Z"].includes(e.key)) anchor.current = "";
      if (e.key === "0") overview();
      if (e.key === "1") center(1);
      if (e.key === "+" || e.key === "=") void zoomIn();
      if (e.key === "-") void zoomOut();
      if (e.key.toLowerCase() === "z") change({ focus: !state.focus, viewport: undefined });
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [menu, state.focus, change, layout, current.id, width, height]);
  const matches = menu !== "find" ? [] : model.list.filter(x => (x.id + " " + x.name).toLowerCase().includes(query.trim().toLowerCase()));
  const result = Math.min(cursor, matches.length - 1);
  const matchIndex = filtered.findIndex(task => task.id === current.id);
  function adjacent(offset: number) {
    const from = matchIndex < 0 && offset < 0 ? 0 : matchIndex;
    const next = filtered[(from + offset + filtered.length) % filtered.length];
    if (next) jump(next.id);
  }
  useEffect(() => {
    if (menu === "find") list.current?.querySelector('[data-hit="true"]')?.scrollIntoView({ block: "nearest" });
  }, [menu, result]);
  function jump(id: string) {
    anchor.current = id;
    pick(id, !narrow);
    setLocate(n => n + 1);
    change({ focus: false });
    setMenu("");
  }
  function choose(id: string) {
    jump(id);
    change({ filter: "" });
    setCursor(0);
    setQuery("");
  }
  return (
    <div className="ws-canvas" data-folded={narrow} data-medium={medium} data-testid="studio-canvas">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={types}
        edgeTypes={edgeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        elementsSelectable={false}
        minZoom={0.12}
        maxZoom={2.5}
        onPaneClick={() => setMenu("")}
        defaultViewport={state.viewport}
        onMoveStart={event => { if (event) anchor.current = ""; }}
        onMoveEnd={(_, v) => change({ viewport: v })}
        proOptions={{ hideAttribution: true }}
      >
        {state.mini && !narrow && (
          <MiniMap
            pannable
            zoomable
            nodeColor={(n) =>
              n.id === current.id
                ? "var(--ws-accent)"
                : bad(model.tasks.get(n.id)?.status || "") || model.tasks.get(n.id)?.status === "cancelled"
                  ? "var(--ws-fail)"
                  : "var(--ws-wire)"
            }
            maskColor="var(--ws-mask)"
          />
        )}
      </ReactFlow>
      <div className="ws-seg ws-tools">
        <button title={t("查找任务 /", "Find task /")} aria-expanded={menu === "find"} onClick={() => setMenu(menu === "find" ? "" : "find")}>
          <Search />
        </button>
        <button
          title={t("筛选", "Filter")}
          aria-pressed={!!state.filter} aria-expanded={menu === "filter"}
          onClick={() => setMenu(menu === "filter" ? "" : "filter")}
        >
          <ListFilter />
        </button>
        <button
          title={t("聚焦上下游 Z", "Focus neighbors Z")}
          aria-pressed={state.focus}
          onClick={() => change({ focus: !state.focus, viewport: undefined })}
        >
          <Focus />
        </button>
      </div>
      {menu && (
        <div className="ws-pop" ref={list} data-menu={menu}>
          {menu === "find" ? (
            <>
              <input
                autoFocus
                aria-label={t("查找名称或编号", "Find by name or ID")}
                placeholder={t("查找名称或编号", "Find by name or ID")}
                value={query}
                onChange={e => { setQuery(e.target.value); setCursor(0); }}
                onKeyDown={(e) => {
                  if (e.nativeEvent.isComposing || !matches.length) return;
                  if (e.key === "Enter") choose(matches[result].id);
                  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                    e.preventDefault();
                    setCursor((result + (e.key === "ArrowUp" ? -1 : 1) + matches.length) % matches.length);
                  }
                }}
              />
              {!matches.length && <p role="status">{t("没有匹配的任务", "No matching tasks")}</p>}
              {matches.map((task, i) => (
                <button key={task.id} data-hit={result === i} title={task.name} onClick={() => choose(task.id)}>
                  <Mark status={task.status} />
                  <code>{short(task.id)}</code>
                  <span>{task.name}</span>
                </button>
              ))}
            </>
          ) : (
            ["", "failed", "revised"].map((filter, i) => (
              <button
                key={filter}
                aria-pressed={filter === state.filter}
                onClick={() => {
                  const first = filter === "failed" ? model.list.find(hasFailures)
                    : filter ? model.list.find(item => links.revisions.has(item.id)) : null;
                  if (first) jump(first.id);
                  change({ filter });
                  setMenu("");
                }}
              >
                {[t("全部任务", "All tasks"), t("出现失败", "With failures"), t("包含修订", "Revised tasks")][i]}
                <small>{[model.list.length, failedCount, links.revisions.size][i]}</small>
              </button>
            ))
          )}
        </div>
      )}
      {state.filter && (
        <div className="ws-seg ws-results" role="group" aria-label={t("筛选结果", "Filter results")}>
          <span aria-live="polite">
            {state.filter === "failed" ? t("出现失败", "With failures") : t("包含修订", "Revised tasks")}
            {" · "}{matchIndex >= 0 ? (matchIndex + 1) + " / " : ""}{filtered.length}
          </span>
          <button title={t("上一项", "Previous match")} disabled={!filtered.length} onClick={() => adjacent(-1)}><ChevronLeft /></button>
          <button title={t("下一项", "Next match")} disabled={!filtered.length} onClick={() => adjacent(1)}><ChevronRight /></button>
          <button title={t("清空筛选", "Clear filter")} onClick={() => change({ filter: "" })}><X /></button>
        </div>
      )}
      <div className="ws-seg ws-zoom" onClickCapture={() => { anchor.current = ""; }}>
        <button title={t("缩小", "Zoom out")} onClick={() => void zoomOut()}>
          <Minus />
        </button>
        <button title={t("定位当前任务 · 100%", "Center task at 100%")} onClick={() => center(1)}><ZoomLabel /></button>
        <button title={t("放大", "Zoom in")} onClick={() => void zoomIn()}>
          <Plus />
        </button>
        <button title={t("适应画布", "Fit canvas")} onClick={() => overview()}>
          <Scan />
        </button>
        {!narrow && <button title={t("导航图", "Minimap")} aria-pressed={state.mini} onClick={() => change({ mini: !state.mini })}>
          <MapIcon />
        </button>}
      </div>
      <div className="ws-legend">
        <button
          disabled={!canCompare}
          data-testid="studio-dependencies"
          aria-pressed={state.early}
          onClick={() => change({ early: !state.early, viewport: undefined })}
        >
          <History />
          {state.early ? t("创建时", "At creation") : t("当前快照", "Current")}
        </button>
        <span>
          ─　{t("依赖", "Links")} {wires.length - revisions}
        </span>
        <span>
          ┄　{t("修订", "Revisions")} {revisions}
        </span>
      </div>
    </div>
  );
}
