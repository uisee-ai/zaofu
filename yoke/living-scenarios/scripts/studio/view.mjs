import * as T from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { apron, kit, tug } from './airfield.mjs';
import { distance } from '../ground.mjs';

const V = T.Vector3;
const aqua = 0x34ffdf,
  coral = 0xff6938;
const clamp = (v, l, h) => Math.max(l, Math.min(v, h));

// One depth buffer for both views. Quantize the reconstructed world-space surface
// into dots. Surface samples describe the display camera, not physical LiDAR returns.
const fragment = `
uniform sampler2D colorBuffer,depthBuffer;
uniform mat4 inverseVP;
uniform float gain,rain,time,grid;
varying vec2 tex;
float hash(vec2 c){return fract(sin(dot(c,vec2(42.26,17.124)))*9234.38);}
void main(){
  vec3 color=texture2D(colorBuffer,tex).rgb;
  float z=texture2D(depthBuffer,tex).x;
  vec4 world=inverseVP*vec4(tex*2.-1.,z*2.-1.,1.);
  vec3 p=world.xyz/world.w;
  vec3 base=pow(max(color,vec3(0.)),vec3(.454545));
  float warm=clamp(base.r-base.g,0.,1.);
  float bright=dot(base,vec3(.2,.7,.1));
  base=(base-.43)*1.13+.42;
  base+=vec3(.035,.014,.008)*smoothstep(.3,.75,bright);
  base=mix(base,base*vec3(.75,.87,1.04),rain*.68);
  if(rain>.0) {
    vec2 cell=tex*vec2(177.,9.);
    cell.x+=cell.y*1.56;
    cell.y+=time*7.;
    float h=hash(floor(cell));
    base+=.2*step(.86,h)*(1.-smoothstep(.0,.12,abs(fract(cell.x)-.5)))*
          (1.-smoothstep(.0,.3,abs(fract(cell.y)-.5)));
  }
  if(gain>.0){
    vec3 normal=abs(normalize(cross(dFdx(p),dFdy(p))));
    vec2 uv=normal.y>max(normal.x,normal.z)?p.xz:(normal.x>normal.z?p.zy:p.xy);
    vec2 g=uv/grid;
    float blob=1.-smoothstep(.04,.31,length(fract(g)-.5));
    float depthEdge=clamp(fwidth(z)*180.,0.,1.);
    float alt=smoothstep(.2,12.,p.y);
    float stripes=1.-smoothstep(.0,.11,abs(fract(p.y/2.)-.5));
    vec3 ink=mix(vec3(.12,.58,.67),vec3(.68,.94,1.),alt);
    vec3 scanner=vec3(.015,.055,.085)+ink*(.18*bright+.32*alt+.065*stripes+blob*.85+depthEdge*.6);
    if(color.g>color.r*1.45 && color.g>.48) scanner=vec3(.14,.96,.85);
    if(warm>.31) scanner=mix(scanner,vec3(1.,.48,.19),.9);
    if(z>.999999) scanner=vec3(.015,.04,.073);
    base=mix(base,scanner,gain);
  }
  float vignette=smoothstep(.35,.8,length(tex-.5));
  gl_FragColor=vec4(base*(1.-vignette*.5),1.);
}`;

export function studio(canvas) {
  const renderer = new T.WebGLRenderer({
    canvas,
    antialias: false,
    alpha: false,
    preserveDrawingBuffer: true,
  });
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = T.PCFSoftShadowMap;
  const target = new T.WebGLRenderTarget(1, 1);
  target.depthTexture = new T.DepthTexture(1, 1, T.UnsignedIntType);
  const screen = new T.Scene(),
    flat = new T.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  const uniforms = {
    colorBuffer: { value: target.texture },
    depthBuffer: { value: target.depthTexture },
    inverseVP: { value: new T.Matrix4() },
    gain: { value: 0 },
    rain: { value: 0 },
    time: { value: 0 },
    grid: { value: 0.65 },
  };
  screen.add(
    new T.Mesh(
      new T.PlaneGeometry(2, 2),
      new T.ShaderMaterial({
        uniforms,
        fragmentShader: fragment,
        vertexShader: 'varying vec2 tex;void main(){tex=uv;gl_Position=vec4(position.xy,0.,1.);}',
      })
    )
  );
  const camera = new T.PerspectiveCamera(42, 1, 0.4, 2100);
  const controls = new OrbitControls(camera, canvas);
  controls.maxPolarAngle = Math.PI * 0.48;
  controls.minDistance = 7;
  controls.maxDistance = 2600;
  controls.enableDamping = false;
  let scene,
    net,
    center,
    radius,
    roads,
    cars,
    mode = 'orbit',
    tags,
    focus,
    drawn,
    ground;
  let dirty = true,
    autoFrame = true;
  controls.addEventListener('change', () => {
    dirty = true;
  });
  controls.addEventListener('start', () => {
    mode = 'orbit';
    dirty = true;
    autoFrame = false;
  });
  function resize() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.setSize(w, h, false);
    const ratio = Math.min(1.55, 2200 / w);
    target.setSize(Math.floor(w * ratio), Math.floor(h * ratio));
    dirty = true;
    if (net && autoFrame) setView(mode);
  }
  resize();
  new ResizeObserver(resize).observe(canvas);

  function setView(view) {
    mode = view;
    autoFrame = mode !== 'follow';
    const offset = view === 'overhead' ? new V(0, 1.68, 0.001) : new V(0.39, 0.93, 1.28);
    const back = offset.clone().normalize();
    const right = new V().crossVectors(camera.up, back).normalize();
    const up = new V().crossVectors(back, right);
    const slope = Math.tan((camera.fov * Math.PI) / 360);
    let range = net.kind === 'apron' ? radius * offset.length() : 24;
    // Fit both endpoints and bends, including the nearer ground in a long, oblique view.
    for (const [x, z] of net.nodes) {
      const delta = new V(x, 0, z).sub(center);
      const halfWidth = Math.abs(delta.dot(right)) + 3;
      const halfHeight = Math.abs(delta.dot(up)) + 4;
      range = Math.max(
        range,
        delta.dot(back) +
          Math.max(
            halfWidth / (slope * camera.aspect * (canvas.clientWidth < 650 ? 0.72 : 0.85)),
            halfHeight / (slope * 0.68)
          )
      );
    }
    controls.maxDistance = Math.max(radius * 4, range * 1.6);
    camera.far = controls.maxDistance + 2 * radius + 300;
    camera.updateProjectionMatrix();
    camera.position.copy(center).addScaledVector(back, range);
    controls.target.copy(center);
    controls.update();
    dirty = true;
  }
  function build(recipe) {
    if (scene) {
      const trash = new Set();
      scene.traverse((m) => {
        if (m.geometry && !m.isSprite) trash.add(m.geometry);
        if (m.material) {
          trash.add(m.material);
          if (m.material.map) trash.add(m.material.map);
        }
        if (m.shadow) trash.add(m.shadow);
      });
      trash.forEach((obj) => obj.dispose());
    }
    scene = new T.Scene();
    net = recipe.network;
    const demo = net.kind === 'apron';
    const k = kit(scene),
      { box, lit, texture, group, sign, glow, batch } = k;
    const bounds = new T.Box3().setFromPoints(net.nodes.map(([x, z]) => new V(x, 0, z)));
    center = bounds.getCenter(new V());
    radius = Math.max(14, bounds.getSize(new V()).length() * 0.61);
    if (demo) {
      center.set(0, 0, -6);
      radius = 105;
    }
    scene.background = new T.Color(0xc6d0da);
    scene.fog = new T.FogExp2(0xadbcd2);
    const sun = new T.DirectionalLight(0xffe0b1, 2.44);
    sun.position.copy(center).addScaledVector(new V(-1, 0.97, -0.38), radius * 1.7);
    sun.target.position.copy(center);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    const r = radius * 1.22;
    Object.assign(sun.shadow.camera, { left: -r, right: r, bottom: -r, top: r, far: radius * 6 });
    sun.shadow.normalBias = 0.045;
    sun.shadow.bias = -0.00014;
    scene.add(sun, sun.target, new T.HemisphereLight(0xcde7ff, 0x8d8496, 1.8));
    const map = texture(512, 512, (ctx, w, h) => {
      ctx.fillStyle = '#828994';
      ctx.fillRect(0, 0, w, h);
      let seed = recipe.seed;
      const random = () => (seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) / 4294967296;
      for (let i = 0; i < 28000; i++) {
        ctx.fillStyle = random() < 0.5 ? '#00071212' : '#fdf6ed13';
        ctx.fillRect(random() * w, random() * h, random() * 4, random() * 3);
      }
      for (let j = 0; j < 4; j++)
        for (let i = 0; i < 4; i++) {
          ctx.strokeStyle = '#28314370';
          ctx.lineWidth = 1.35;
          ctx.strokeRect(i * 128, j * 128, 128, 128);
          ctx.fillStyle = 'rgba(20,34,48,' + random() * 0.16 + ')';
          ctx.fillRect(i * 128, j * 128, 128, 128);
        }
    });
    map.wrapS = map.wrapT = T.RepeatWrapping;
    map.repeat.set(radius / 2, radius / 2);
    ground = new T.Mesh(new T.PlaneGeometry(radius * 12, radius * 12), new T.MeshStandardMaterial({ map }));
    ground.position.copy(center);
    ground.rotation.x = -Math.PI / 2;
    ground.receiveShadow = true;
    scene.add(ground);
    if (demo) apron(k, recipe.seed);
    const lane = net.kind === 'photo' ? clamp(net.width * 0.75, 2.5, 7) : 7.7;
    if (net.kind === 'photo') {
      box(scene, 0x767d86, 0, 0.014, 0, net.width, 0.02, net.length);
      for (const side of [-1, 1]) {
        box(scene, 0xefecdb, (side * net.width) / 2, 0.036, 0, 0.12, 0.05, net.length);
        for (let z = -net.length / 2; z <= net.length / 2; z += Math.max(4, net.length / 14)) {
          box(scene, 0x89908e, side * (net.width / 2 + 0.45), 0.48, z, 0.16, 0.94, 0.16);
          box(scene, 0xeeb24d, side * (net.width / 2 + 0.45), 0.9, z, 0.19, 0.21, 0.19);
        }
      }
    }

    const markers = [];
    for (const [i, [u, v]] of net.edges.entries()) {
      const [x, z] = net.nodes[u],
        [xx, zz] = net.nodes[v],
        len = distance(net.nodes[u], net.nodes[v]);
      const road = group(scene, (x + xx) / 2, 0, (z + zz) / 2);
      road.rotation.y = -Math.atan2(zz - z, xx - x);
      box(road, 0x384757, 0, 0.03, 0, len + 0.18, 0.028, lane);
      for (const s of [-1, 1]) {
        box(road, 0xefecdb, 0, 0.052, s * (lane / 2 - 0.2), len, 0.018, 0.13);
        if (demo)
          for (let j = 2; j < len; j += 4)
            box(road, 0xffb950, j - len / 2, 0.054, s * (lane / 2 + 0.17), 2, 0.018, 0.13);
      }
      if (demo || (net.kind === 'map' && len >= 10 && net.edges.length <= 24)) {
        const id = sign(road, String(i + 1).padStart(2, '0'), 0, 0.067, -2.05, 3.1, 1.6, '#f9f4e9');
        id.rotation.x = -Math.PI / 2;
      }
      markers.push([road, len]);
    }
    for (const [i, id] of [net.start, net.end].entries()) {
      const [x, z] = net.nodes[id];
      if (demo) {
        box(scene, 0x6c7d8e, x, 2.47, z - 11, 14, 4.94, 8);
        box(scene, 0xb0bac2, x, 5, z - 11, 15, 0.38, 9);
        box(scene, 0x253749, x, 2, z - 6.97, 11, 3, 0.17);
        sign(scene, i ? 'GATE  24' : 'CARGO', x, 4.28, z - 6.86, 7, 1.38);
      }
      const ring = new T.Mesh(new T.RingGeometry(2.25, 2.55, 48), lit(aqua));
      ring.position.set(x, 0.11, z);
      ring.rotation.x = -Math.PI / 2;
      scene.add(ring);
      glow(scene, aqua, x, 0.3, z, 7);
    }
    batch(scene);
    roads = markers.map(([p, len]) => {
      const beam = box(p, lit(aqua), 0, 0.103, 0, len, 0.026, 0.48);
      const halo = box(
        p,
        new T.MeshBasicMaterial({ color: aqua, transparent: true, opacity: 0.19, depthWrite: false }),
        0,
        0.087,
        0,
        len,
        0.01,
        1.38
      );
      const block = group(p);
      box(block, lit(coral), 0, 0.61, 0, 0.28, 1.1, lane);
      for (let j = 0; j < lane - 0.4; j += 1.15)
        box(block, lit(0xfffae4), 0, 0.62, j - lane / 2 + 0.44, 0.32, 1.14, 0.46).rotation.x = 0.26;
      for (const s of [-1, 1]) glow(block, coral, 0, 1.22, s * (lane / 2 - 0.32), 3.7);
      return { beam, halo, block };
    });
    cars = Array.from({ length: recipe.fleet }, (_, i) => {
      const body = tug(k, i + 1);
      batch(body);
      const cube = new T.EdgesGeometry(new T.BoxGeometry(4.45, 2.57, 2.43));
      const wire = new T.LineSegments(cube, new T.LineBasicMaterial({ color: 0x80fff7, transparent: true }));
      wire.position.y = 1.32;
      body.add(wire);
      return { body, wire };
    });
    tags = document.querySelector('#labels');
    tags.replaceChildren();
    for (const [i, id] of [net.start, net.end].entries()) {
      const div = document.createElement('div');
      div.className = 'tag';
      div.textContent = i
        ? demo
          ? 'B   ·   24 号机位'
          : 'B   ·   终点'
        : demo
          ? 'A   ·   分拣中心'
          : 'A   ·   起点';
      div.dataset.id = id;
      tags.append(div);
    }
    focus = document.createElement('div');
    focus.className = 'tag actor';
    tags.append(focus);
    drawn = null;
    setView('orbit');
  }
  function project(node, x, y, z) {
    const p = new V(x, y, z).project(camera);
    node.hidden = p.z > 1 || p.z < 0 || p.x < -1 || p.x > 1 || p.y > 0.93 || p.y < -0.83;
    node.style.transform = `translate(${(p.x + 1) * canvas.clientWidth * 0.5}px,${(1 - p.y) * canvas.clientHeight * 0.5}px) translate(-50%,-100%)`;
  }
  function render(frame, seconds, perception) {
    // An edit or undo can replace the snapshot without changing the playback tick.
    if (!dirty && frame === drawn) return;
    drawn = frame;
    const closed = new Set(frame.closed),
      active = new Set(frame.plan?.roads);
    roads.forEach(({ beam, halo, block }, i) => {
      block.visible = closed.has(i + 1);
      beam.visible = halo.visible = block.visible || active.has(i + 1);
      beam.material.color.setHex(block.visible ? coral : aqua);
      halo.material.color.copy(beam.material.color);
    });
    cars.forEach((c) => {
      c.body.visible = false;
    });
    for (const a of frame.active) {
      const { body, wire } = cars[a.id - 1];
      body.visible = true;
      body.position.set(a.x, 0.075, a.z);
      body.rotation.y = -a.heading;
      wire.visible = perception > 0;
      wire.material.opacity = perception;
    }
    const a = frame.active[0];
    if (mode === 'follow' && a) {
      controls.target.set(a.x, 1.4, a.z);
      camera.position
        .copy(controls.target)
        .add(
          new V(
            -13 * Math.cos(a.heading) - 7 * Math.sin(a.heading),
            6,
            -13 * Math.sin(a.heading) + 7 * Math.cos(a.heading)
          )
        );
      controls.update();
    }
    camera.updateMatrixWorld();
    for (const t of tags.querySelectorAll('[data-id]')) {
      const [x, z] = net.nodes[t.dataset.id];
      project(t, x, 3, z);
    }
    if (a) {
      focus.textContent = 'T–' + String(a.id).padStart(2, '0');
      project(focus, a.x, 4.25, a.z);
    } else focus.hidden = true;
    ground.material.color.setScalar(frame.rain ? 0.58 : 1);
    uniforms.time.value = seconds;
    uniforms.rain.value = frame.rain ? 1 : 0;
    const range = camera.position.distanceTo(controls.target);
    scene.fog.density = Math.min(0.00255, 0.445 / range);
    uniforms.grid.value = clamp(range / 180, 0.08, 1.6);
    uniforms.gain.value = perception;
    uniforms.inverseVP.value.multiplyMatrices(camera.matrixWorld, camera.projectionMatrixInverse);
    renderer.setRenderTarget(target);
    renderer.render(scene, camera);
    renderer.setRenderTarget(null);
    renderer.render(screen, flat);
    dirty = false;
  }
  return { build, render, setView, view: () => mode };
}
