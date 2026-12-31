export const CARD_WIDTH = 208;
export const CARD_HEIGHT = 88;
export const COLUMN_STEP = CARD_WIDTH + 66;
export const ROW_STEP = CARD_HEIGHT + 24;

type Point = [number, number];
type Placement = { task: { id: string }; position: { x: number; y: number } };

// Limit each corner to half the shorter segment so short turns stay inside the gap.
function rounded(points: Point[]) {
  const [start, ...rest] = points;
  let path = `M ${start.join(" ")}`;
  for (let i = 0; i < rest.length - 1; i++) {
    const [x, y] = rest[i];
    const [px, py] = points[i];
    const [nx, ny] = rest[i + 1];
    const r = Math.min(10, (Math.abs(px - x) + Math.abs(py - y)) / 2, (Math.abs(nx - x) + Math.abs(ny - y)) / 2);
    path += ` L ${x + Math.sign(px - x) * r} ${y + Math.sign(py - y) * r}`;
    path += ` Q ${x} ${y} ${x + Math.sign(nx - x) * r} ${y + Math.sign(ny - y) * r}`;
  }
  return path + " L " + rest[rest.length - 1].join(" ");
}

// Desktop cards share one row grid. Long dependencies can follow the nearest
// shared gutter without searching for obstacles on every zoom or selection.
export function routeEdges(placed: Placement[]) {
  const positions = new Map(placed.map(({ task, position }) => [task.id, position]));
  // Offset the dashed revision lanes from solid dependency trunks.
  const inset = (ROW_STEP - CARD_HEIGHT) / 2 - 4;
  return (source: string, target: string, revision: boolean) => {
    const a = positions.get(source);
    const b = positions.get(target);
    if (!a || !b) return "";
    if (revision) {
      const x = a.x + CARD_WIDTH / 2, y = a.y + CARD_HEIGHT;
      const end = b.x + CARD_WIDTH / 2;
      if (b.y === a.y + ROW_STEP) {
        if (x === end) return rounded([[x, y], [end, b.y]]);
        return rounded([[x, y], [x, y + inset], [end, y + inset], [end, b.y]]);
      }
      const side = a.x < b.x ? b.x - 12 : b.x + CARD_WIDTH + 12;
      return rounded([[x, y], [x, y + inset], [side, y + inset], [side, b.y - inset], [end, b.y - inset], [end, b.y]]);
    }
    const x = a.x + CARD_WIDTH, y = a.y + CARD_HEIGHT / 2;
    const end = b.y + CARD_HEIGHT / 2;
    if (b.x === a.x + COLUMN_STEP) {
      if (y === end) return rounded([[x, y], [b.x, end]]);
      const mid = (x + b.x) / 2;
      return rounded([[x, y], [mid, y], [mid, end], [b.x, end]]);
    }
    const lane = y + (end < y ? -ROW_STEP : ROW_STEP) / 2;
    return rounded([[x, y], [x + 22, y], [x + 22, lane], [b.x - 22, lane], [b.x - 22, end], [b.x, end]]);
  };
}
