import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { calibrate, photoRoute, routeFromGeoJSON, routeFromGPX } from './ground.mjs';
import { compareRuns, createRun, shortest, validate, command, example, airport, HZ } from './apron.mjs';

const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-7, `${a} != ${b}`);
const closePoint = (a, b) => a.forEach((n, i) => near(n, b[i]));
const guide = readFileSync(new URL('../references/scenario-edits.md', import.meta.url), 'utf8');
assert.deepEqual(JSON.parse(guide.split('```json')[1].split('```')[0]), example);

// Synthetic camera with known perspective, independent of the four-point solver.
const project = (x, z) => {
  const q = 1 + (60 - z) / 20;
  return [0.5 + (0.1 * (x - 4)) / q, 0.15 + 0.72 / q];
};
const anchors = [
  [0.1, 0.87],
  [0.9, 0.87],
  [0.6, 0.33],
  [0.4, 0.33],
];
const lens = calibrate(anchors, 8, 60);
for (let x = 0; x <= 8; x++)
  for (let z = 0; z <= 60; z += 5) {
    closePoint(lens.image([x, z]), project(x, z));
    closePoint(lens.ground(project(x, z)), [x, z]);
  }
const photo = photoRoute(anchors, 8, 60, [[0.6, 0.51]]);
closePoint(photo.nodes[1], [2, 10]);
const useNetwork = (network) => validate({ ...example, network, events: [] });
useNetwork(JSON.parse(JSON.stringify(photo)));
assert.throws(() => useNetwork({ ...photo, length: 61 }));
assert.throws(() => photoRoute(anchors, 8, 60, [[0, 0]]));
assert.throws(() => photoRoute(anchors, 8, 60, [project(4, 18), project(4, 30)]));
assert.throws(() => calibrate(anchors.toReversed(), 8, 60));
assert.throws(() =>
  calibrate(
    anchors.map(() => [0, 0]),
    8,
    60
  )
);
assert.throws(() => calibrate(anchors, 8, 0));

const line = (coordinates) => ({ type: 'LineString', coordinates });
const feature = (geometry) => ({ type: 'Feature', geometry, properties: {} });
const a = [120, 30],
  b = [120.001, 30],
  c = [120.001, 30.001],
  d = [120, 30.0005];
const map = routeFromGeoJSON({
  type: 'FeatureCollection',
  features: [feature(line([a, b, c])), feature(line([a, d, c]))],
});
assert.equal(map.nodes.length, 4);
assert.ok(map.nodes[1][0] > 96 && map.nodes[1][0] < 97);
assert.ok(map.nodes[2][1] < -111 && map.nodes[2][1] > -112);
useNetwork(map);
assert.deepEqual(shortest(map, 0, new Set([1])).roads, [3, 4]);
assert.equal(shortest(map, 0, new Set([1, 3])), null);
assert.throws(() =>
  useNetwork({
    ...map,
    edges: [
      [0, 1],
      [3, 2],
    ],
  })
);
assert.throws(() => useNetwork(routeFromGeoJSON(line([a, a, c]))));
assert.throws(() => routeFromGeoJSON(line([[30, 120], c])));
assert.throws(() => routeFromGeoJSON(line([a, [121, 30]])));
assert.throws(() => routeFromGeoJSON(line([a, ['120', 30]])));
const gpx = (coords) => ({
  documentElement: { localName: 'gpx' },
  querySelector: () => null,
  querySelectorAll: () => [
    {
      children: coords.map(([lon, lat]) => ({
        localName: 'trkpt',
        getAttribute: (k) => String(k === 'lon' ? lon : lat),
      })),
    },
  ],
});
assert.deepEqual(routeFromGPX(gpx([a, b, c])), routeFromGeoJSON(line([a, b, c])));
assert.throws(() => routeFromGPX({ ...gpx([]), doctype: {} }));
assert.throws(() => routeFromGPX({ ...gpx([]), querySelectorAll: () => [{}, {}] }));
assert.throws(() => routeFromGPX(gpx([a, []])));

const dry = command(example, '基线');
const blocked = command(example, '第 6 秒封闭 3 号路');
assert.deepEqual(command(dry, '部署 10 辆车，第 6 秒封闭 3 号路，第 12 秒开始下雨'), example);
assert.deepEqual(command(dry, 'close road 3 at 6s, rain at 12s'), example);
assert.equal(command(example, '4 tugs and rain at 12s').fleet, 4);
assert.deepEqual(command(example, 'baseline'), dry);
for (const bad of [
  '',
  'rain at 601s',
  'close road 1 at 0.2s',
  'open road 3 at 1s',
  '第 6 秒封闭 99 号路',
  'close road 3 at 6s, open road 3 at 6s',
  'rain at 0s, rain at 1s',
  '21 tugs',
  '1 tug, 2 tugs',
  '下午五点下雨',
  'rain at 1s, unknown',
  '<script>doSomething()</script>',
]) {
  assert.throws(() => command(example, bad));
}
assert.throws(() => validate({ ...example, events: [{ at: 3, rain: true, extra: 1 }] }));
assert.throws(() => validate({ ...example, events: [...example.events].reverse() }));
assert.throws(() => validate({ ...example, network: { ...airport, kind: ['apron'] } }));
assert.throws(() => validate({ ...example, seed: 0 }));
assert.throws(() => validate({ ...example, network: null }));

const arms = compareRuns(example);
assert.deepEqual(
  [arms.base, arms.roads, arms.edit].map((run) => run.at(45).complete),
  [5, 4, 1]
);
assert.equal(compareRuns(blocked).roads, null);
assert.equal(arms.edit.at(18).rain, true);
assert.equal(arms.roads.at(18).rain, false);
assert.deepEqual(arms.base.at(18).plan.roads, [1, 2, 3, 4, 5]);
assert.deepEqual(arms.edit.at(18).plan.roads, [1, 2, 6, 7, 8, 4, 5]);
const lateArms = compareRuns(command(example, 'rain at 600s'));
assert.equal(lateArms.base.at(645).tick, 645 * HZ);
const metrics = [];
for (const [params, count, first, finish, path] of [
  [dry, 5, 25.1, 61.4, [1, 2, 3, 4, 5]],
  [blocked, 4, 30.25, 66.55, [1, 2, 6, 7, 8, 4, 5]],
  [example, 1, 43.95, 89.3, [1, 2, 6, 7, 8, 4, 5]],
]) {
  const run = createRun(params);
  const snapshot = run.at(45);
  assert.equal(snapshot.complete, count);
  assert.equal(snapshot.first, first);
  assert.equal(run.at(run.seconds).finish, finish);
  assert.deepEqual(snapshot.route, path);
  near(snapshot.travel, shortest(airport, 0, new Set(snapshot.closed)).metres);
  const repeat = createRun(JSON.parse(JSON.stringify(params)));
  let last = 0,
    travel = 0;
  for (let i = 0; i <= run.seconds * HZ; i++) {
    const f = run.at(i / HZ);
    assert.deepEqual(f, repeat.at(i / HZ));
    assert.equal(f.tick, i);
    assert.ok(f.complete >= last && f.complete + f.active.length <= params.fleet);
    assert.ok(f.travel >= travel && f.travel - travel <= 7 / HZ + 1e-8);
    assert.equal(new Set(f.active.map((a) => a.id)).size, f.active.length);
    last = f.complete;
    travel = f.travel;
  }
  snapshot.route.push(999);
  assert.deepEqual(run.at(45).route, path);
  metrics.push({ events: params.events.length, at45: count, first, finish, metres: +travel.toFixed(2) });
}
for (const seed of [1, 42, 6307, 999999]) {
  const input = { ...example, seed };
  const control = createRun(command(input, 'baseline'));
  const edit = createRun(input);
  assert.deepEqual(edit.at(5.95), control.at(5.95));
  assert.deepEqual(edit.at(6).closed, [3]);
  assert.equal(edit.at(11.95).rain, false);
  assert.equal(edit.at(12).rain, true);
  near(edit.at(12.05).travel - edit.at(12).travel, 4 / HZ);
  assert.equal(edit.at(edit.seconds).complete, 10);
  assert.deepEqual(edit.at(5.95), control.at(5.95));
}
assert.notDeepEqual(createRun({ ...example, seed: 1 }).at(10), createRun(example).at(10));
const late = createRun(command(example, 'close road 3 at 10s'));
assert.deepEqual(late.at(10).route, [1, 2, 3]);
assert.equal(late.at(45).first, 25.1);
const hold = createRun(command(example, '第 0 秒封闭 1 号路，第 15 秒恢复 1 号路'));
assert.equal(hold.at(15).travel, 0);
assert.ok(hold.at(15.05).travel > 0);
assert.equal(hold.at(90).complete, 10);
assert.equal(createRun(command(dry, 'close road 5 at 0s')).at(90).complete, 0);
assert.equal(createRun(command(dry, 'rain at 0s, stop rain at 30s')).at(30).rain, false);
console.log(JSON.stringify({ calibrationSamples: 117, seeds: 4, metrics }, null, 2));
