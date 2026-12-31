import { distance, photoRoute, requireValue as check, within } from './ground.mjs';

export const HZ = 20;
const int = (n, min, max) => Number.isInteger(n) && within(n, min, max);
export const airport = {
  kind: 'apron',
  nodes: [
    [-83, 15],
    [-53, 15],
    [-32, 0],
    [31, 0],
    [54, -15],
    [83, -15],
    [-13, 32],
    [10, 32],
  ],
  edges: [
    [0, 1],
    [1, 2],
    [2, 3],
    [3, 4],
    [4, 5],
    [2, 6],
    [6, 7],
    [7, 3],
  ],
  start: 0,
  end: 5,
};
export const example = {
  version: 1,
  seed: 6307,
  fleet: 10,
  network: airport,
  events: [
    { at: 6, road: 3, closed: true },
    { at: 12, rain: true },
  ],
};

export function shortest(net, start, closed = new Set()) {
  const best = net.nodes.map(() => Infinity),
    previous = [],
    done = new Set();
  best[start] = 0;
  while (true) {
    let u = -1;
    for (let i = 0; i < best.length; i++) {
      if (!done.has(i) && best[i] < (u < 0 ? Infinity : best[u])) u = i;
    }
    if (u < 0) return null;
    if (u === net.end) break;
    done.add(u);
    for (let j = 0; j < net.edges.length; j++) {
      const [a, b] = net.edges[j];
      if (a !== u || closed.has(j + 1)) continue;
      const cost = best[a] + distance(net.nodes[a], net.nodes[b]);
      if (cost < best[b]) {
        best[b] = cost;
        previous[b] = j;
      }
    }
  }
  const roads = [];
  for (let node = net.end; node !== start; node = net.edges[previous[node]][0])
    roads.unshift(previous[node] + 1);
  return { roads, metres: best[net.end] };
}

function exact(obj, fields) {
  const expected = fields.split(' ');
  return (
    obj &&
    typeof obj === 'object' &&
    !Array.isArray(obj) &&
    Object.keys(obj).length === expected.length &&
    expected.every((k) => Object.hasOwn(obj, k))
  );
}
export function validate(recipe) {
  check(
    exact(recipe, 'version seed fleet network events') &&
      recipe.version === 1 &&
      int(recipe.seed, 1, 999999) &&
      int(recipe.fleet, 1, 20),
    'Invalid recipe header'
  );
  const net = recipe.network;
  check(typeof net?.kind === 'string', 'Invalid network kind');
  const { nodes, edges, start, end } = net;
  const fields = { photo: 'width length corners trace', map: 'origin', apron: '' };
  check(
    Object.hasOwn(fields, net.kind) && exact(net, ('kind nodes edges start end ' + fields[net.kind]).trim()),
    'Invalid network fields'
  );
  check(
    Array.isArray(nodes) &&
      within(nodes.length, 2, 256) &&
      nodes.every(
        (point) => Array.isArray(point) && point.length === 2 && point.every((v) => within(v, -2000, 2000))
      ) &&
      int(start, 0, nodes.length - 1) &&
      int(end, 0, nodes.length - 1) &&
      start !== end,
    'Invalid endpoints or geometry'
  );
  const seen = new Set();
  check(Array.isArray(edges) && within(edges.length, 1, 384), 'Invalid network size');
  for (const edge of edges) {
    check(
      Array.isArray(edge) &&
        edge.length === 2 &&
        edge.every((n) => int(n, 0, nodes.length - 1)) &&
        distance(nodes[edge[0]], nodes[edge[1]]) >= 1 &&
        !seen.has(edge.join()),
      'Duplicate or short road'
    );
    seen.add(edge.join());
  }
  if (net.kind === 'map')
    check(
      nodes.every(([x, z]) => Math.hypot(x, z) <= 2000) &&
        Array.isArray(net.origin) &&
        net.origin.length === 2 &&
        within(net.origin[0], -180, 180) &&
        within(net.origin[1], -80, 80),
      'Invalid reference origin'
    );
  if (net.kind === 'apron' || net.kind === 'photo') {
    if (net.kind === 'photo') check(Array.isArray(net.trace), 'Invalid photo trace');
    const ref = net.kind === 'apron' ? airport : photoRoute(net.corners, net.width, net.length, net.trace);
    check(
      ['nodes', 'edges', 'start', 'end'].every(
        (key) => JSON.stringify(net[key]) === JSON.stringify(ref[key])
      ),
      'Geometry conflicts with reference'
    );
  }
  const route = shortest(net, start);
  check(route && route.metres <= 2000, 'No connected route up to 2 km');
  let time = -1,
    rain = false;
  const closed = new Set();
  check(Array.isArray(recipe.events) && recipe.events.length <= 24, 'Invalid event list');
  const atTick = new Set();
  for (const e of recipe.events) {
    check(int(e.at, 0, 600) && e.at >= time, 'Use ordered whole seconds from 0 to 600');
    if (time !== e.at) atTick.clear();
    time = e.at;
    if (exact(e, 'at rain')) {
      check(typeof e.rain === 'boolean' && e.rain !== rain && !atTick.has(0), 'Conflicting rain change');
      atTick.add(0);
      rain = e.rain;
    } else {
      check(
        exact(e, 'at road closed') &&
          int(e.road, 1, edges.length) &&
          typeof e.closed === 'boolean' &&
          e.closed !== closed.has(e.road) &&
          !atTick.has(e.road),
        'Conflicting or unknown road'
      );
      atTick.add(e.road);
      if (e.closed) closed.add(e.road);
      else closed.delete(e.road);
    }
  }
  return recipe;
}

// Parse a complete replacement schedule. This is a deliberately small bilingual grammar.
export function command(current, text) {
  check(typeof text === 'string' && text.length <= 512, 'Use a short scenario instruction');
  const command = text
    .trim()
    .toLowerCase()
    .replace(/[。.!！]$/, '');
  let fleet = current.fleet,
    changed = false;
  const events = [];
  if (!['基线', '清除事件', 'reset', 'baseline'].includes(command)) {
    const parts = command.split(/\s*(?:[,，;；、]|\n|然后| and )\s*/);
    for (const piece of parts) {
      const s = piece.trim();
      let m = s.match(/^(?:部署|设置)?\s*(\d+)\s*(?:辆(?:车|牵引车|无人车)?|vehicles?|tugs?)$/);
      if (m) {
        check(!changed, 'Fleet given twice');
        changed = true;
        fleet = Number(m[1]);
        continue;
      }
      m = s.match(/^第?\s*(\d+)\s*秒\s*(封闭|关闭|开放|恢复|解封)\s*(\d+)\s*号(?:道)?路$/);
      if (m) {
        events.push({ at: +m[1], road: +m[3], closed: ['封闭', '关闭'].includes(m[2]) });
        continue;
      }
      m = s.match(/^(close|reopen|open) road (\d+) at (\d+)\s*(?:s|seconds?)$/);
      if (m) {
        events.push({ at: +m[3], road: +m[2], closed: m[1] === 'close' });
        continue;
      }
      m = s.match(/^第?\s*(\d+)\s*秒\s*(开始下雨|下雨|降雨|雨停|停止降雨)$/);
      if (m) {
        events.push({ at: +m[1], rain: !['雨停', '停止降雨'].includes(m[2]) });
        continue;
      }
      m = s.match(/^(rain|start rain|stop rain) at (\d+)\s*(?:s|seconds?)$/);
      if (m) {
        events.push({ at: +m[2], rain: m[1] !== 'stop rain' });
        continue;
      }
      throw new TypeError('Unsupported instruction');
    }
  }
  return validate({ ...current, fleet, events: events.sort((a, b) => a.at - b.at) });
}

export function createRun(input, minimumSeconds = 0) {
  const { network: net, seed, fleet, events } = validate(structuredClone(input));
  const lengths = net.edges.map(([u, v]) => distance(net.nodes[u], net.nodes[v]));
  const direct = shortest(net, net.start);
  check(int(minimumSeconds, 0, 645), 'Invalid duration');
  const seconds = Math.max(
    90,
    minimumSeconds,
    Math.ceil(direct.metres / 4) + fleet * 4 + 10,
    (events.at(-1)?.at || 0) + 45
  );
  // The seed only jitters dispatch times. Replanning must not consume randomness.
  const cars = Array.from({ length: fleet }, (_, i) => ({
    id: i + 1,
    release: i * 4 * HZ + (i ? (seed * 17 + i * 23) % HZ : 0),
    node: net.start,
    edge: 0,
    d: 0,
    travel: 0,
    arrived: null,
    heading: 0,
    history: [],
    x: net.nodes[net.start][0],
    z: net.nodes[net.start][1],
  }));
  let tick = 0,
    rain = false,
    closed = new Set(),
    index = 0,
    routes = new Map();
  const plan = (node) => {
    if (!routes.has(node)) routes.set(node, shortest(net, node, closed));
    return routes.get(node);
  };
  const applyEvents = () => {
    if (index < events.length && events[index].at * HZ === tick) {
      while (index < events.length && events[index].at * HZ === tick) {
        const e = events[index++];
        if ('rain' in e) rain = e.rain;
        else if (e.closed) closed.add(e.road);
        else closed.delete(e.road);
      }
      routes.clear();
    }
  };
  const advance = () => {
    for (const car of cars) {
      if (car.arrived !== null || tick < car.release) continue;
      const road = car.edge || plan(car.node)?.roads[0];
      if (!road) continue;
      // The outgoing lane must have a clear entry. Existing traffic can clear a closed road.
      if (!car.edge) {
        if (cars.some((next) => next.edge === road && next.d < 5)) continue;
        car.edge = road;
        car.history = [...car.history, road];
      }
      const [a, b] = net.edges[road - 1],
        [x, z] = net.nodes[a],
        [xx, zz] = net.nodes[b];
      const length = lengths[road - 1],
        last = car.d;
      car.d = Math.min(length, last + (rain ? 4 : 7) / HZ);
      car.travel += car.d - last;
      car.x = x + ((xx - x) * car.d) / length;
      car.z = z + ((zz - z) * car.d) / length;
      car.heading = Math.atan2(zz - z, xx - x);
      if (car.d >= length) {
        car.edge = 0;
        car.d = 0;
        car.node = b;
        if (b === net.end) car.arrived = tick + 1;
      }
    }
    tick++;
  };
  function snapshot() {
    // Schedule at t affects admission over [t, t+1), and is visible at t.
    applyEvents();
    const rest = cars.filter((c) => c.arrived === null);
    return {
      tick,
      rain,
      closed: [...closed],
      complete: fleet - rest.length,
      active: rest
        .filter((c) => tick >= c.release)
        .map((c) => ({ id: c.id, x: c.x, z: c.z, heading: c.heading, edge: c.edge })),
      finish: rest.length ? null : Math.max(...cars.map((c) => c.arrived)) / HZ,
      first: cars[0].arrived === null ? null : cars[0].arrived / HZ,
      travel: cars[0].travel,
      route: cars[0].history,
      plan: plan(net.start),
    };
  }
  const frames = [snapshot()];
  for (let i = 0; i < seconds * HZ; i++) {
    advance();
    frames.push(snapshot());
  }
  return {
    seconds,
    direct,
    at(seconds) {
      check(Number.isFinite(seconds), 'Invalid seek');
      return structuredClone(frames[Math.min(frames.length - 1, Math.max(0, Math.round(seconds * HZ)))]);
    },
  };
}

export function compareRuns(input) {
  const edit = createRun(input);
  const roads = input.events.filter((e) => 'road' in e);
  const arm = (events) => createRun({ ...input, events }, edit.seconds);
  return {
    edit,
    base: arm([]),
    roads: roads.length && roads.length < input.events.length ? arm(roads) : null,
  };
}
