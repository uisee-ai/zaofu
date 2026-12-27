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
  useViewport,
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
  type Dependencies,
  type Studio,
  type StudioTask,
  type Translator,
} from "./studioModel";
import { duration } from "./workflowIndexModel";

export function Mark({ status }: { status: string }) {
  const Icon = done(status) ? Check : bad(status) ? CircleAlert : status === "cancelled" ? X : Circle;
  return (
    <i className="ws-mark" data-state={done(status) ? "ok" : bad(status) || status === "cancelled" ? "bad" : "other"}>
      <Icon size={11} strokeWidth={2.7} />
    </i>
  );
}
type Card = Node<{ task: StudioTask; picked: boolean; faded: boolean; compact: boolean; select: () => void }, "task">;
function TaskCard({ data }: NodeProps<Card>) {
  const { task, picked, faded, select, compact } = data;
  const fails = task.tries.filter((a) => bad(a.status)).length;
  const durationLabel = task.end > task.start && task.start ? duration(Math.floor((task.end - task.start) / 1000)) : "";
  const time = durationLabel.replace(/m \d+s$/, "m");
  return (
    <div className="ws-node" data-active={picked} data-dim={faded} data-bad={bad(task.status) || task.status === "cancelled"}>
      <Handle type="target" position={Position.Left} />
      <Handle type="target" id="rev-in" position={Position.Top} />
      <button type="button" aria-pressed={picked} onClick={select} title={task.id + " · " + task.name} data-task={task.id}>
        <span>
          <Mark status={task.status} />
          <code>{short(task.id)}</code>
          <small>
            {fails ? (
              <>
                <CircleAlert size={12} /> {fails}
              </>
            ) : (
              time
            )}
          </small>
        </span>
        {!compact && <strong>{task.name}</strong>}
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
// Fold columns into a vertical list on narrow screens. Route the bus
// through the gutter between groups, never through an intervening card.
function FoldedEdge({ sourceX, sourceY, targetX, targetY, style, data }: EdgeProps) {
  const mid = Number(data?.divider);
  const path = ["M", sourceX, sourceY, "h", 16, "V", mid, "H", targetX - 16, "V", targetY, "h", 16].join(" ");
  return <BaseEdge path={path} style={{ ...style, strokeLinejoin: "round" }} />;
}
const edgeTypes = { folded: FoldedEdge };
const types = { task: TaskCard };
export type CanvasState = { focus: boolean; early: boolean; filter: string; mini: boolean; viewport?: Viewport };
interface Props {
  model: Studio;
  links: Dependencies;
  current: StudioTask;
  pick: (id: string) => void;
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
  const canvas = useRef<HTMLDivElement>(null);
  const viewport = useViewport();
  const { fitView, zoomIn, zoomOut, zoomTo, setCenter, getViewport } = useReactFlow();
  const initialized = useNodesInitialized();
  const width = useStore((store) => store.width),
    height = useStore((store) => store.height);
  const narrow = width > 0 && width < 650;
  const w = narrow ? 292 : 180,
    h = narrow ? 38 : 70;
  const ports = cardPorts(w, h);
  const fit = { padding: narrow ? 0.21 : 0.08, maxZoom: 1.16, minZoom: 0.12 };
  const columns = useMemo(
    () => placeTasks(model.list, links, current.id, state.focus),
    [model, links, state.focus, current.id],
  );
  const dividers = new Map<string, number>();
  let depth = -1,
    divider = 0;
  let group = -1;
  const placed = narrow
    ? columns
        .slice()
        .sort((a, b) => a.position.x - b.position.x)
        .map(({ task, position }, i) => {
          if (depth !== position.x) group++;
          const y = i * 46 + group * 19;
          if (depth !== position.x) {
            divider = y - 14;
            depth = position.x;
          }
          dividers.set(task.id, divider);
          return { task, position: { x: 0, y } };
        })
    : columns;
  const ids = new Set(placed.map((p) => p.task.id));
  const nodes: Card[] = placed.map(({ task, position }) => ({
    id: task.id,
    position,
    type: "task",
    width: w,
    height: h,
    handles: ports,
    measured: { width: w, height: h },
    data: {
      task,
      picked: current.id === task.id,
      compact: viewport.zoom < 0.47,
      select: () => pick(task.id),
      faded:
        state.filter === "failed"
          ? !task.tries.some((a) => bad(a.status)) && !bad(task.status)
          : state.filter === "revised"
            ? !links.revisions.has(task.id)
            : false,
    },
  }));
  const edges: Edge[] = [];
  function connect(source: string, target: string, revision = false) {
    if (!ids.has(source) || !ids.has(target)) return;
    const active = source === current.id || target === current.id;
    edges.push({
      id: [encodeURIComponent(source), encodeURIComponent(target), revision].join(":"),
      source,
      target,
      type: revision ? "straight" : narrow ? "folded" : "smoothstep",
      data: { divider: dividers.get(target) },
      zIndex: active ? 2 : 0,
      ...(revision
        ? {
            sourceHandle: "rev-out",
            targetHandle: "rev-in",
            label: narrow ? undefined : t("修订", "Revision"),
            labelStyle: { fill: "var(--ws-accent)", fontSize: "var(--text-12)" },
            labelBgStyle: { fill: "var(--ws-paper)", stroke: "var(--ws-line)" },
            labelBgBorderRadius: 5,
            labelBgPadding: [6, 4] as [number, number],
          }
        : { pathOptions: { borderRadius: 14 } }),
      style: {
        stroke: active ? "var(--ws-accent)" : revision ? "var(--ws-link)" : "var(--ws-wire)",
        strokeWidth: active ? 2.3 : 1.4,
        strokeDasharray: revision ? "5 5" : undefined,
      },
    });
  }
  for (const id of ids) {
    for (const from of links.up.get(id) || []) connect(from, id);
    const task = model.tasks.get(id)!;
    for (const prior of task.supersedes) connect(prior, id, true);
  }
  const layoutKey = JSON.stringify([state.focus, state.early, narrow, placed.map((p) => [p.task.id, p.position])]);
  const lastLayout = useRef(state.viewport ? layoutKey : "");
  const previousSize = useRef("");
  const selected = placed.find((p) => p.task.id === current.id)?.position;
  useEffect(() => {
    if (!initialized || !width || !height) return;
    const size = [width, height].join(":");
    const resized = previousSize.current && previousSize.current !== size;
    previousSize.current = size;
    if (resized || lastLayout.current !== layoutKey) {
      lastLayout.current = layoutKey;
      void fitView(fit);
      return;
    }
    const el = canvas.current;
    if (!el || !selected) return;
    const { x, y, zoom } = getViewport(),
      px = x + selected.x * zoom,
      py = y + selected.y * zoom;
    if (px < 0 || py < 20 || px + w * zoom > el.clientWidth || py + h * zoom > el.clientHeight)
      void setCenter(selected.x + w / 2, selected.y + h / 2, { zoom, duration: 160 });
  }, [layoutKey, current.id, initialized, width, height]);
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
      if (e.key === "0") void fitView(fit);
      if (e.key === "1") void zoomTo(1);
      if (e.key === "+" || e.key === "=") void zoomIn();
      if (e.key === "-") void zoomOut();
      if (e.key.toLowerCase() === "z") change({ focus: !state.focus, viewport: undefined });
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [menu, state.focus, change]);
  const matches = model.list.filter((x) => (x.id + " " + x.name).toLowerCase().includes(query.toLowerCase()));
  function choose(id: string) {
    pick(id);
    change({ focus: false, filter: "" });
    setMenu("");
    setQuery("");
  }
  return (
    <div className="ws-canvas" ref={canvas} data-folded={narrow} data-testid="studio-canvas">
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
        onMoveEnd={(_, v) => change({ viewport: v })}
        fitView={!state.viewport}
        fitViewOptions={fit}
        proOptions={{ hideAttribution: true }}
      >
        {state.mini && (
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
        <button title={t("查找任务 /", "Find task /")} onClick={() => setMenu(menu === "find" ? "" : "find")}>
          <Search />
        </button>
        <button
          title={t("筛选", "Filter")}
          aria-pressed={!!state.filter}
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
        <div className="ws-pop">
          {menu === "find" ? (
            <>
              <input
                autoFocus
                placeholder={t("查找名称或编号", "Find by name or ID")}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && matches[0]) choose(matches[0].id);
                }}
              />
              {matches.map((task) => (
                <button key={task.id} onClick={() => choose(task.id)}>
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
                  change({ filter });
                  setMenu("");
                }}
              >
                {[t("全部任务", "All tasks"), t("出现失败", "With failures"), t("包含修订", "Revised tasks")][i]}
              </button>
            ))
          )}
        </div>
      )}
      <div className="ws-seg ws-zoom">
        <button title={t("缩小", "Zoom out")} onClick={() => void zoomOut()}>
          <Minus />
        </button>
        <button onClick={() => void zoomTo(1)}>{Math.round(viewport.zoom * 100)}%</button>
        <button title={t("放大", "Zoom in")} onClick={() => void zoomIn()}>
          <Plus />
        </button>
        <button title={t("适应画布", "Fit canvas")} onClick={() => void fitView(fit)}>
          <Scan />
        </button>
        <button title={t("导航图", "Minimap")} aria-pressed={state.mini} onClick={() => change({ mini: !state.mini })}>
          <MapIcon />
        </button>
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
          ─　{t("依赖", "Links")} {edges.filter((e) => !e.sourceHandle).length}
        </span>
        <span>
          ┄　{t("修订", "Revisions")} {edges.filter((e) => e.sourceHandle).length}
        </span>
      </div>
    </div>
  );
}
