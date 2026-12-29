// Flat-ground imports. Coordinates in the simulation are metres [east, south].
export function requireValue(condition, message) {
  if (!condition) throw new TypeError(message);
}
export const within = (n, min, max) => Number.isFinite(n) && n >= min && n <= max;
const pair = (p) => Array.isArray(p) && p.length === 2 && p.every(Number.isFinite);
export const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);

function transform(from, to) {
  // Solve the eight free coefficients of a planar homography with partial pivoting.
  const rows = from.flatMap(([x, y], i) => {
    const [u, v] = to[i];
    return [
      [x, y, 1, 0, 0, 0, -u * x, -u * y, u],
      [0, 0, 0, x, y, 1, -v * x, -v * y, v],
    ];
  });
  for (let i = 0; i < 8; i++) {
    let best = i;
    for (let j = i + 1; j < 8; j++) if (Math.abs(rows[j][i]) > Math.abs(rows[best][i])) best = j;
    [rows[i], rows[best]] = [rows[best], rows[i]];
    const scale = rows[i][i];
    requireValue(Math.abs(scale) > 1e-10, 'Singular calibration');
    rows[i] = rows[i].map((v) => v / scale);
    for (let j = 0; j < 8; j++)
      if (j !== i) {
        const factor = rows[j][i];
        rows[j] = rows[j].map((v, k) => v - factor * rows[i][k]);
      }
  }
  const [a, b, c, d, e, f, g, h] = rows.map((r) => r[8]);
  return ([x, y]) => {
    const w = g * x + h * y + 1;
    requireValue(Math.abs(w) > 1e-8, 'Point too close to horizon');
    return [(a * x + b * y + c) / w, (d * x + e * y + f) / w];
  };
}

export function calibrate(corners, width, length) {
  requireValue(within(width, 2, 50) && within(length, 5, 500), 'Invalid dimensions in metres');
  requireValue(
    Array.isArray(corners) &&
      corners.length === 4 &&
      corners.every((p) => pair(p) && p.every((n) => within(n, 0, 1))),
    'Expected four normalized image points'
  );
  // Near left, near right, far right, far left. Image y increases downward.
  for (let i = 0; i < 4; i++) {
    const [a, b, c] = [0, 1, 2].map((k) => corners[(i + k) % 4]);
    requireValue(
      (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]) < -0.0001,
      'Use a convex road rectangle in the indicated order'
    );
  }
  const plane = [
    [0, length],
    [width, length],
    [width, 0],
    [0, 0],
  ];
  const unproject = transform(corners, plane);
  return {
    image: transform(plane, corners),
    ground(pixel) {
      requireValue(pair(pixel), 'Invalid point');
      const xy = unproject(pixel);
      requireValue(
        within(xy[0], -1e-6, width + 1e-6) && within(xy[1], -1e-6, length + 1e-6),
        'Trace only inside the measured rectangle'
      );
      return xy;
    },
  };
}

export function photoRoute(corners, width, length, trace = []) {
  const lens = calibrate(corners, width, length);
  requireValue(Array.isArray(trace) && trace.length <= 128, 'Too many route guides');
  const points = [[width / 2, length], ...trace.map(lens.ground), [width / 2, 0]];
  for (let i = 1; i < points.length; i++) {
    requireValue(points[i - 1][1] - points[i][1] >= 1, 'Trace from near to far, at least 1 m apart');
  }
  return {
    kind: 'photo',
    width,
    corners,
    length,
    trace,
    nodes: points.map(([x, z]) => [x - width / 2, z - length / 2]),
    edges: points.slice(1).map((_, i) => [i, i + 1]),
    start: 0,
    end: points.length - 1,
  };
}

export function routeFromGeoJSON(input) {
  // Each ordered feature is a directed polyline. Explicit shared vertices form junctions.
  const features = input?.type === 'FeatureCollection' ? input.features : [input];
  requireValue(Array.isArray(features) && within(features.length, 1, 64), 'Expected 1–64 route lines');
  const lines = features.map((f) => {
    const g = f?.type === 'Feature' ? f.geometry : f;
    requireValue(
      g?.type === 'LineString' && Array.isArray(g.coordinates) && within(g.coordinates.length, 2, 256),
      'Use GeoJSON LineStrings with 2–256 vertices'
    );
    return g.coordinates;
  });
  const nodes = [],
    edges = [],
    keys = new Map();
  const origin = lines[0][0];
  const ids = lines.map((line) =>
    line.map((p) => {
      requireValue(
        Array.isArray(p) &&
          (p.length === 2 || p.length === 3) &&
          p.every(Number.isFinite) &&
          within(p[0], -180, 180) &&
          within(p[1], -80, 80),
        'Expected longitude, latitude in degrees'
      );
      const s = (6371008.8 * Math.PI) / 180;
      const x = (p[0] - origin[0]) * s * Math.cos((origin[1] * Math.PI) / 180);
      const z = (origin[1] - p[1]) * s;
      requireValue(Math.hypot(x, z) <= 2000, 'Route exceeds local 2 km projection');
      const key = Math.round(x * 100) + ',' + Math.round(z * 100);
      if (!keys.has(key)) {
        keys.set(key, nodes.length);
        nodes.push([x, z]);
      }
      return keys.get(key);
    })
  );
  for (const line of ids) for (let i = 1; i < line.length; i++) edges.push([line[i - 1], line[i]]);
  requireValue(nodes.length <= 256 && edges.length <= 384, 'Network too large');
  return { kind: 'map', nodes, edges, start: ids[0][0], end: ids[0].at(-1), origin: origin.slice(0, 2) };
}

// Supply the browser's XML parser as an argument. Never join discontinuous GPX tracks.
export function routeFromGPX(doc) {
  requireValue(
    doc?.documentElement?.localName === 'gpx' && !doc.doctype && !doc.querySelector('parsererror'),
    'Invalid GPX'
  );
  const segments = [...doc.querySelectorAll('trkseg,rte')];
  requireValue(segments.length === 1, 'Choose a single GPX track segment or route');
  const points = [...segments[0].children].filter((p) => ['rtept', 'trkpt'].includes(p.localName));
  return routeFromGeoJSON({
    type: 'LineString',
    coordinates: points.map((el) =>
      ['lon', 'lat'].map((k) => {
        const v = el.getAttribute(k)?.trim();
        requireValue(v && /^[-+]?\d+(\.\d+)?$/.test(v), 'Missing GPX position');
        return Number(v);
      })
    ),
  });
}
