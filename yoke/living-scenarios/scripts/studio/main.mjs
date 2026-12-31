import { command, example, compareRuns, validate, HZ } from '../apron.mjs';
import { calibrate, routeFromGeoJSON, routeFromGPX, photoRoute } from '../ground.mjs';
import { studio } from './view.mjs';

const el = (id) => document.getElementById(id);
const set = (id, text) => {
  el(id).textContent = text;
};
function fail(error) {
  set('fatal', '三维画面无法启动，请使用支持 WebGL 2 的浏览器。 ' + error.message);
  el('fatal').hidden = false;
}
window.addEventListener('error', (event) => fail(event.error || event));
const view = studio(el('world'));
let recipe,
  edit,
  base,
  roads,
  history = [],
  branch = 'edit',
  t = 18,
  playing = false,
  rate = 1,
  prev = 0,
  mode = '',
  last = '';
const fmt = (s) =>
  String(Math.floor(s / 60)).padStart(2, '0') +
  ':' +
  Math.floor(s % 60)
    .toString()
    .padStart(2, '0');
function eventText(e) {
  return 'rain' in e ? (e.rain ? '开始下雨' : '雨停') : (e.closed ? '封闭 ' : '开放 ') + e.road + ' 号路';
}
function pause() {
  playing = false;
  set('play', '▶');
  el('play').setAttribute('aria-label', '播放');
}
function seek(time) {
  pause();
  t = Math.max(0, Math.min(edit.seconds, time));
  last = '';
}
function choose(arm) {
  branch = arm;
  for (const b of el('branches').children) b.setAttribute('aria-pressed', b.dataset.branch === arm);
}
function load(input, seconds, save = true) {
  const next = validate(input);
  const arms = compareRuns(next);
  const rebuild =
    !recipe || recipe.fleet !== next.fleet || recipe.network !== next.network || recipe.seed !== next.seed;
  if (rebuild) view.build(next);
  if (save && recipe) {
    history.push({ recipe, t, branch });
    if (history.length > 10) history.shift();
  }
  recipe = next;
  ({ edit, base, roads } = arms);
  el('roadsOnly').hidden = !roads;
  seek(seconds);
  choose('edit');
  el('undo').disabled = !history.length;
  set('message', '');
  const net = recipe.network;
  set('headline', { map: '地图路线回放', apron: '机坪行李转运', photo: '照片标定道路' }[net.kind]);
  set(
    'eyebrow',
    { map: 'ROUTE   /   WGS84', apron: '示例机场 · T2', photo: 'PHOTO   /   GROUND' }[net.kind]
  );
  set('metadata', recipe.fleet + ' 辆车　·　' + net.edges.length + ' 段路　·　种子 ' + recipe.seed);
  el('clock').max = edit.seconds;
  set('duration', fmt(edit.seconds));
  el('events').replaceChildren();
  el('ticks').replaceChildren();
  el('cmd').value = recipe.events.map((e) => '第 ' + e.at + ' 秒' + eventText(e)).join('，') || '基线';
  for (const e of recipe.events) {
    const b = document.createElement('button'),
      time = document.createElement('time');
    time.textContent = fmt(e.at);
    b.append(time, eventText(e));
    b.onclick = () => {
      choose('edit');
      seek(e.at);
    };
    el('events').append(b);
    const mark = document.createElement('i');
    mark.className = 'tick';
    mark.style.left = (e.at / edit.seconds) * 100 + '%';
    el('ticks').append(mark);
  }
  if (!recipe.events.length) set('events', '无干预');
}
function frame(now) {
  if (playing) {
    t = Math.min(t + Math.min((now - prev) / 1000, 0.2) * rate, edit.seconds);
    if (t >= edit.seconds) pause();
  }
  prev = now;
  const time = Math.round(t * HZ) / HZ,
    gain = +el('gain').value;
  const key = [time, gain, branch].join('/');
  if (last !== key) {
    last = key;
    const b = base.at(time);
    current = branch === 'base' ? b : (branch === 'roads' ? roads : edit).at(time);
    projectCars(recipe.network, current);
    const route = current.plan;
    const before = b.complete,
      n = current.complete,
      fleet = recipe.fleet;
    set('done', n);
    set('count', '/ ' + fleet + ' 辆');
    set('before', before + ' / ' + fleet);
    el('barA').style.width = (n / fleet) * 100 + '%';
    el('barB').style.width = (before / fleet) * 100 + '%';
    set('time', fmt(time) + '.' + String((current.tick % HZ) * 5).padStart(2, '0'));
    el('clock').value = time;
    set('blend', '感知 ' + gain + '%');
    const note = { apron: '合成机坪', map: '局部投影 · 平面近似', photo: '单平面标定 · 推演环境' }[
      recipe.network.kind
    ];
    set(
      'caption',
      note +
        '　/　' +
        (gain ? '视点表面采样 · 非实测雷达' : '示意仿真') +
        '　/　' +
        (current.rain ? '雨天 4' : '晴天 7') +
        ' m/s'
    );
    set('distance', route ? route.metres.toFixed(1) + ' m' : '暂无通路');
    set('travel', current.travel.toFixed(1) + ' m');
    set('first', current.first !== null ? current.first.toFixed(2) + ' s' : '未到达');
    [...el('events').children].forEach((btn, i) =>
      btn.classList.toggle(
        'active',
        (branch === 'edit' || (branch === 'roads' && 'road' in recipe.events[i])) &&
          recipe.events[i].at <= time
      )
    );
    let reason = '沿最短通路行驶';
    if (!route) reason = '起终点不连通，新车等待放行';
    else if (route.metres > base.direct.metres + 0.01)
      reason =
        '绕行 ' +
        route.roads.slice(0, 8).join(' → ') +
        (route.roads.length > 8 ? '…' : '') +
        '，增加 ' +
        (route.metres - base.direct.metres).toFixed(1) +
        ' m';
    if (current.finish !== null) reason = '全部到达，用时 ' + current.finish.toFixed(2) + ' s';
    set(
      'reason',
      reason +
        '。' +
        (n === before
          ? '与同期基线持平。'
          : '较同期基线' + (n < before ? '少 ' : '多 ') + Math.abs(n - before) + ' 辆到达。')
    );
  }
  view.render(current, time, gain / 100);
  if (mode !== view.view()) {
    mode = view.view();
    for (const b of el('views').children) b.setAttribute('aria-pressed', b.dataset.view === mode);
  }
  requestAnimationFrame(frame);
}
let current;
for (const b of el('views').children) b.onclick = () => view.setView(b.dataset.view);
for (const b of el('branches').children) b.onclick = () => choose(b.dataset.branch);
el('compare').onclick = () => seek(45);
el('clock').oninput = (e) => seek(+e.target.value);
el('gain').oninput = pause;
el('reality').onclick = () => {
  pause();
  el('gain').value = 0;
};
el('blend').onclick = () => {
  pause();
  el('gain').value = 100;
};
el('play').onclick = () => {
  if (playing) return pause();
  if (t >= edit.seconds) t = 0;
  prev = performance.now();
  playing = true;
  set('play', 'Ⅱ');
  el('play').setAttribute('aria-label', '暂停');
};
el('restart').onclick = () => seek(0);
el('speed').onclick = () => {
  rate = rate === 4 ? 0.5 : rate * 2;
  set('speed', rate + '×');
};
document.onkeydown = (e) => {
  if (e.code === 'Space' && e.target === document.body && !document.querySelector('dialog[open]')) {
    e.preventDefault();
    el('play').click();
  }
};
el('apply').onclick = () => {
  try {
    load(command(recipe, el('cmd').value), t);
  } catch {
    set('message', '未应用。请核对语句、路号与时间，避免重复或矛盾事件。');
  }
};
el('seed').onclick = () => load({ ...recipe, seed: (recipe.seed % 999999) + 1 }, t);
el('undo').onclick = () => {
  const prior = history.pop();
  if (prior) {
    load(prior.recipe, prior.t, false);
    choose(prior.branch);
  }
};
el('grammar').onclick = () => {
  pause();
  el('rules').showModal();
};
el('closeRules').onclick = () => el('rules').close();
for (const sample of [
  '基线',
  '第 6 秒封闭 3 号路',
  '第 6 秒封闭 3 号路，第 20 秒开放 3 号路',
  '部署 10 辆车，第 6 秒封闭 3 号路，第 12 秒开始下雨',
  '第 5 秒封闭 1 号路，第 15 秒开放 1 号路',
  'close road 3 at 6s, rain at 12s, stop rain at 30s',
]) {
  const b = document.createElement('button');
  b.textContent = sample;
  b.style.margin = '3px 3px 3px 0';
  b.onclick = () => {
    el('cmd').value = sample;
    el('rules').close();
    el('cmd').focus();
  };
  el('samples').append(b);
}
el('save').onclick = () => {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(recipe, null, 2)], { type: 'application/json' }));
  a.download = 'aeris-' + recipe.network.kind + '-' + recipe.seed + '.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
};
function panel(photo) {
  el('mapbox').hidden = photo;
  el('photobox').hidden = !photo;
  set('problem', '');
}
el('load').onclick = () => {
  pause();
  panel(false);
  el('input').showModal();
};
el('close').onclick = () => el('input').close();
el('showPhoto').onclick = () => panel(true);
el('showMap').onclick = () => panel(false);
function accept(next) {
  load(next, next.network.kind === 'apron' ? 18 : 2);
  el('gain').value = '0';
  el('input').close();
}
function fresh(network) {
  return { version: 1, seed: 6307, fleet: network.kind === 'photo' ? 1 : 5, events: [], network };
}
el('defaultScene').onclick = () => accept(example);
el('mapDemo').onclick = () => {
  set('problem', '');
  const main = [
    [0, 0],
    [0.0004, 0.0002],
    [0.00085, 0.0002],
    [0.0011, 0.00065],
    [0.0016, 0.00072],
  ];
  const bypass = [main[1], [0.00065, -0.00018], [0.00115, 0], main[3]];
  const features = [main, bypass].map((coordinates) => ({
    type: 'Feature',
    properties: {},
    geometry: { type: 'LineString', coordinates },
  }));
  el('raw').value = JSON.stringify({ type: 'FeatureCollection', features });
};
el('routeFile').onchange = async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  if (file.size > 1e6) {
    el('raw').value = '';
    set('problem', '文件过大');
    return;
  }
  el('raw').value = '';
  try {
    el('raw').value = await file.text();
    set('problem', '');
  } catch {
    set('problem', '无法读取路线文件。');
  }
};
el('useMap').onclick = () => {
  try {
    const data = el('raw').value.trim();
    if (new Blob([data]).size > 1e6 || /<!doctype/i.test(data)) throw Error();
    if (data.startsWith('<'))
      return accept(fresh(routeFromGPX(new DOMParser().parseFromString(data, 'application/xml'))));
    const parsed = JSON.parse(data);
    accept(parsed.version !== undefined ? validate(parsed) : fresh(routeFromGeoJSON(parsed)));
  } catch {
    set('problem', '未导入。请检查格式、坐标、路段连通性、事件与尺寸限制。');
  }
};

const canvas = el('photo');
let source,
  points = [];
// Keep only a downsampled reference in this tab. Exports contain geometry, never pixels.
const photos = new WeakMap();
function rememberPhoto(net) {
  const preview = document.createElement('canvas');
  preview.width = Math.min(640, canvas.width);
  preview.height = Math.max(1, Math.round((preview.width * canvas.height) / canvas.width));
  preview.getContext('2d').drawImage(source, 0, 0, preview.width, preview.height);
  photos.set(net, { preview, lens: calibrate(net.corners, net.width, net.length) });
}
function projectCars(net, frame) {
  const dest = el('projection'),
    ref = photos.get(net);
  dest.hidden = !ref;
  if (!ref) return;
  const { preview, lens } = ref;
  const w = (dest.width = preview.width),
    h = (dest.height = preview.height);
  const ctx = dest.getContext('2d');
  const pixel = (x, z) => {
    const [u, v] = lens.image([x + net.width / 2, z + net.length / 2]);
    return [u * w, v * h];
  };
  ctx.drawImage(preview, 0, 0);
  ctx.beginPath();
  for (const [x, z] of net.nodes) ctx.lineTo(...pixel(x, z));
  ctx.lineWidth = w * 0.008;
  ctx.strokeStyle = '#51ffd8';
  ctx.stroke();
  for (const car of frame.active) {
    const [x, y] = pixel(car.x, car.z);
    ctx.beginPath();
    ctx.arc(x, y, w * 0.026, 0, Math.PI * 2);
    ctx.strokeStyle = '#102130';
    ctx.fillStyle = '#ffb350';
    ctx.fill();
    ctx.stroke();
  }
}
function draw() {
  if (!source) return;
  set('problem', '');
  canvas.hidden = false;
  canvas.width = Math.min(1100, source.width);
  canvas.height = Math.round((canvas.width * source.height) / source.width);
  const ctx = canvas.getContext('2d'),
    w = canvas.width,
    h = canvas.height;
  ctx.drawImage(source, 0, 0, w, h);
  points.forEach(([x, y], i) => {
    ctx.fillStyle = i < 4 ? '#63ffde' : '#ffad55';
    ctx.strokeStyle = ctx.fillStyle;
    ctx.lineWidth = w / 280;
    ctx.beginPath();
    ctx.arc(x * w, y * h, w / 66, 0, Math.PI * 2);
    ctx.fill();
    if (i < 4 && points.length >= 4) {
      const next = points[(i + 1) % 4];
      ctx.beginPath();
      ctx.moveTo(x * w, y * h);
      ctx.lineTo(next[0] * w, next[1] * h);
      ctx.stroke();
    }
    ctx.fillStyle = '#102130';
    ctx.textAlign = 'center';
    ctx.font = 'bold ' + w / 50 + 'px monospace';
    ctx.fillText(i + 1, x * w, y * h + w * 0.007);
  });
  set(
    'pointInfo',
    points.length < 4
      ? '下一点 · ' + ['近左', '近右', '远右', '远左'][points.length]
      : '已标定 4 角 · ' + (points.length - 4) + ' 个途经点 · 宽度和长度请按实际尺寸填写'
  );
}
el('sample').onclick = () => {
  source?.close?.();
  source = document.createElement('canvas');
  source.width = 900;
  source.height = 450;
  const c = source.getContext('2d');
  const sky = c.createLinearGradient(0, 0, 0, 450);
  sky.addColorStop(0, '#5493cd');
  sky.addColorStop(0.23, '#eff7ee');
  sky.addColorStop(0.231, '#657360');
  sky.addColorStop(1, '#9d9a70');
  c.fillStyle = sky;
  c.fillRect(0, 0, 900, 450);
  c.fillStyle = '#414954';
  c.beginPath();
  c.moveTo(70, 450);
  c.lineTo(450, 100);
  c.lineTo(830, 450);
  c.fill();
  c.strokeStyle = 'white';
  c.lineWidth = 4;
  c.beginPath();
  c.moveTo(80, 450);
  c.lineTo(450, 100);
  c.lineTo(820, 450);
  c.stroke();
  c.setLineDash([18, 12]);
  c.beginPath();
  c.moveTo(450, 450);
  c.lineTo(450, 100);
  c.stroke();
  c.fillStyle = '#172329';
  c.font = '24px sans-serif';
  c.fillText('合成道路 · 8 × 60 m', 28, 46);
  points = [
    [0.16, 0.86],
    [0.84, 0.86],
    [0.565, 0.344],
    [0.435, 0.344],
  ];
  el('width').value = 8;
  el('length').value = 60;
  draw();
};
el('imageFile').onchange = async (e) => {
  const f = e.target.files[0];
  if (!f) return;
  try {
    if (!/^image\/(jpeg|png|webp)$/.test(f.type) || f.size > 12e6) throw Error();
    const next = await createImageBitmap(f);
    if (next.width * next.height > 32e6 || next.height > next.width * 4 || next.width > next.height * 10) {
      next.close();
      throw Error();
    }
    source?.close?.();
    source = next;
    points = [];
    draw();
    set('problem', '');
  } catch {
    source?.close?.();
    source = null;
    points = [];
    canvas.hidden = true;
    set('pointInfo', '');
    set('problem', '无法读取。请使用 12 MB、3200 万像素以内的道路照片。');
  }
};
canvas.onclick = (e) => {
  const r = canvas.getBoundingClientRect(),
    s = Math.min(r.width / canvas.width, r.height / canvas.height);
  const x = (e.clientX - r.left - r.width / 2) / (canvas.width * s) + 0.5;
  const y = (e.clientY - r.top - r.height / 2) / (canvas.height * s) + 0.5;
  if (Math.min(x, y) >= 0 && Math.max(x, y) <= 1 && points.length < 132) {
    points.push([x, y]);
    draw();
  }
};
el('back').onclick = () => {
  points.pop();
  draw();
};
el('usePhoto').onclick = () => {
  try {
    const net = photoRoute(points.slice(0, 4), +el('width').value, +el('length').value, points.slice(4));
    rememberPhoto(net);
    accept(fresh(net));
  } catch {
    set('problem', '请按顺序点选凸四边形，路线点应在框内，并从近到远至少相隔 1 米。');
  }
};
load(example, 18, false);
requestAnimationFrame(frame);
