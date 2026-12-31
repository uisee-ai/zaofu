// Original procedural miniature. All distances use the simulation's metre scale.
import * as T from 'three';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';

const ivory = 0xe4eaf1,
  charcoal = 0x182434,
  glass = 0x25405b,
  amber = 0xffad38,
  paint = 0xff6937;
export function kit(root) {
  const palette = new Map();
  const boxShape = new T.BoxGeometry(),
    tubeShape = new T.CylinderGeometry(1, 1, 1, 20);
  const sphere = new T.SphereGeometry(1, 24, 16);
  function mat(color) {
    if (color?.isMaterial) return color;
    if (!palette.has(color)) {
      const shiny = color === glass;
      palette.set(
        color,
        new T.MeshStandardMaterial({ color, roughness: shiny ? 0.22 : 0.78, metalness: shiny ? 0.25 : 0.05 })
      );
    }
    return palette.get(color);
  }
  const lit = (c) => new T.MeshBasicMaterial({ color: c });
  const part = (p, g, c, x, y, z, w, h, d) => {
    const mesh = new T.Mesh(g, mat(c));
    mesh.position.set(x, y, z);
    mesh.scale.set(w, h, d);
    mesh.castShadow = mesh.receiveShadow = !mesh.material.isMeshBasicMaterial;
    p.add(mesh);
    return mesh;
  };
  const box = (p, c, ...args) => part(p, boxShape, c, ...args);
  const tube = (p, c, x, y, z, r, h) => part(p, tubeShape, c, x, y, z, r, h, r);
  const orb = (p, c, ...args) => part(p, sphere, c, ...args);
  function group(p, x = 0, y = 0, z = 0) {
    const g = new T.Group();
    g.position.set(x, y, z);
    p.add(g);
    return g;
  }
  function texture(w, h, draw) {
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    draw(canvas.getContext('2d'), w, h);
    const map = new T.CanvasTexture(canvas);
    map.colorSpace = T.SRGBColorSpace;
    map.anisotropy = 4;
    return map;
  }
  function sign(p, text, x, y, z, w, h, color = '#edfaff', background = '', rotation = 0) {
    const map = texture(512, 128, (ctx, W, H) => {
      if (background) {
        ctx.fillStyle = background;
        ctx.fillRect(0, 0, W, H);
      }
      ctx.fillStyle = color;
      ctx.font = 'bold 93px Arial';
      ctx.textAlign = 'center';
      ctx.fillText(text, W * 0.5, H * 0.76, W * 0.94);
    });
    const plane = new T.Mesh(
      new T.PlaneGeometry(w, h),
      new T.MeshBasicMaterial({
        map,
        transparent: true,
        depthWrite: false,
        side: T.DoubleSide,
      })
    );
    plane.position.set(x, y, z);
    plane.rotation.y = rotation;
    p.add(plane);
    return plane;
  }
  const glowMap = texture(96, 96, (ctx) => {
    const grad = ctx.createRadialGradient(48, 48, 0, 48, 48, 48);
    for (const [t, a] of [
      [0, 1],
      [0.1, 0.55],
      [0.34, 0.15],
      [1, 0],
    ])
      grad.addColorStop(t, 'rgba(255,255,255,' + a + ')');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 96, 96);
  });
  function glow(p, c, x, y, z, w) {
    const light = new T.Sprite(
      new T.SpriteMaterial({ map: glowMap, color: c, depthWrite: false, blending: T.AdditiveBlending })
    );
    light.scale.set(w, w, 1);
    light.position.set(x, y, z);
    p.add(light);
    return light;
  }
  const shade = new T.MeshBasicMaterial({
    map: glowMap,
    color: 0x050b14,
    transparent: true,
    opacity: 0.85,
    depthWrite: false,
  });
  function shadow(p, x, z, w, d) {
    const m = new T.Mesh(new T.PlaneGeometry(w, d), shade);
    m.rotation.x = -Math.PI / 2;
    m.position.set(x, 0.083, z);
    p.add(m);
  }
  // Bake repeated scenery into material batches while retaining independent movable actors.
  function batch(p) {
    p.updateWorldMatrix(true, true);
    const inverse = p.matrixWorld.clone().invert(),
      buckets = new Map();
    p.traverse((m) => {
      if (!m.isMesh || m.material.transparent || m.geometry !== boxShape) return;
      const list = buckets.get(m.material) ?? [];
      list.push(m);
      buckets.set(m.material, list);
    });
    for (const [material, list] of buckets) {
      if (list.length < 3) continue;
      const chunks = list.map((m) =>
        m.geometry.clone().applyMatrix4(inverse.clone().multiply(m.matrixWorld))
      );
      const merged = new T.Mesh(mergeGeometries(chunks), material);
      merged.castShadow = merged.receiveShadow = list[0].castShadow;
      list.forEach((m) => m.removeFromParent());
      chunks.forEach((g) => g.dispose());
      p.add(merged);
    }
  }
  return { root, box, tube, orb, sign, lit, part, texture, shadow, glow, group, batch };
}

function aircraft(k, x, z, trim, angle) {
  const { root, group, box, orb, tube, sign, lit, shadow, glow } = k;
  const p = group(root, x, 0, z);
  p.rotation.y = angle;
  shadow(p, 0, 0, 19, 60);
  // Build a swept, tapered fuselage through elliptical sections.
  const body = new T.BufferGeometry(),
    vertices = [],
    indices = [];
  const sections = [
    [-18, 0.16, 3.38],
    [-17.5, 0.92, 3.42],
    [-16.2, 1.58, 3.78],
    [-14.3, 1.94, 4],
    [-12, 2, 4],
    [9, 2, 4],
    [12, 1.78, 4.18],
    [15, 1.18, 4.77],
    [18.8, 0.34, 5.35],
  ];
  for (let i = 0; i < sections.length; i++) {
    const [dz, r, h] = sections[i];
    for (let j = 0; j < 32; j++) {
      const t = (j / 16) * Math.PI;
      vertices.push(r * Math.sin(t), h + r * Math.cos(t), dz);
      const a = i * 32 + j,
        b = i * 32 + ((j + 1) % 32);
      if (i) indices.push(a - 32, a, b, b, b - 32, a - 32);
    }
  }
  body.setAttribute('position', new T.Float32BufferAttribute(vertices, 3));
  body.setIndex(indices);
  body.computeVertexNormals();
  const skin = new T.MeshStandardMaterial({ color: ivory, side: T.DoubleSide, roughness: 0.4 });
  const fuselage = new T.Mesh(body, skin);
  fuselage.castShadow = fuselage.receiveShadow = true;
  p.add(fuselage);
  orb(p, glass, 0, 4.29, -16.25, 1.61, 0.54, 1.06);
  const port = lit(0xff4925),
    green = lit(0x42ffdc);
  for (const side of [-1, 1]) {
    const sweep = (color, s, y, d, span, width, depth, skew, rise) => {
      const shape = new T.BoxGeometry(span, depth, width);
      const xyz = shape.attributes.position;
      for (let j = 0; j < xyz.count; j++) {
        const t = xyz.getX(j) / span + 0.5;
        xyz.setXYZ(
          j,
          side * (s + t * span),
          y + xyz.getY(j) * (1 - t * 0.67) + t * rise,
          d + xyz.getZ(j) * (1 - t * 0.68) + t * skew
        );
      }
      shape.computeVertexNormals();
      const m = new T.Mesh(shape, new T.MeshStandardMaterial({ color, side: T.DoubleSide }));
      m.castShadow = m.receiveShadow = true;
      p.add(m);
    };
    sweep(0xb6c5d3, 0.8, 2.9, 0.9, 16.7, 7, 0.63, 6.3, 1.55);
    sweep(trim, 14, 4.16, 5.88, 3.6, 2.6, 0.22, 1.35, 0.35);
    sweep(0xcbd2dc, 0.4, 5.2, 14.6, 6.3, 3.4, 0.34, 2, 0.9);
    box(p, trim, side * 17.54, 5.02, 7.46, 0.14, 1.65, 1.55).rotation.x = 0.32;
    box(p, side === 1 ? green : port, side * 17.6, 4.57, 6.25, 0.23, 0.19, 0.21);
    glow(p, side === 1 ? 0x65fff1 : 0xff593c, side * 17.6, 4.72, 6.25, 1.2);
    const engine = group(p, side * 6, 1.95, -0.82);
    for (const [dz, r, l, c] of [
      [0, 1.12, 3.8, trim],
      [-1.85, 1.15, 0.33, ivory],
      [-2.04, 0.96, 0.12, charcoal],
      [1.99, 0.83, 1.3, 0x61697b],
      [2.67, 0.61, 0.36, charcoal],
    ]) {
      tube(engine, c, 0, 0, dz, r, l).rotation.x = Math.PI / 2;
    }
    box(p, ivory, side * 6, 3.05, 0.15, 0.34, 1, 3);
    for (let i = 0; i < 23; i++) box(p, glass, side * 1.972, 4.45, -10.1 + i * 0.89, 0.078, 0.36, 0.29);
    for (const dz of [-11.45, 10.2]) box(p, 0x8299ac, side * 1.921, 4, dz, 0.15, 1.6, 0.84);
    sign(p, 'A E R I S', side * 2.03, 3.67, -6.7, 6.7, 1.28, '#0a2648', '', (side * Math.PI) / 2);
    box(p, 0x667687, side * 2.7, 1.35, 2, 0.18, 2.5, 0.2);
    for (const dz of [1.55, 2.37])
      tube(p, charcoal, side * 2.7, 0.53, dz, 0.5, 0.72).rotation.z = Math.PI / 2;
  }
  box(p, 0x657484, 0, 1.49, -13, 0.15, 2.35, 0.2);
  tube(p, charcoal, 0, 0.41, -13, 0.4, 0.57).rotation.z = Math.PI / 2;
  const fin = new T.Shape();
  fin.moveTo(10.3, 4.94);
  fin.lineTo(16.9, 12.4);
  fin.lineTo(19.2, 12.4);
  fin.lineTo(18.1, 5.1);
  const rudder = new T.Mesh(
    new T.ExtrudeGeometry(fin, { depth: 0.25, bevelEnabled: false }),
    new T.MeshStandardMaterial({ color: trim })
  );
  rudder.rotation.y = -Math.PI / 2;
  rudder.castShadow = true;
  p.add(rudder);
  for (const side of [-1, 1]) box(p, ivory, 0.125 + side * 0.16, 9, 16.38, 0.05, 1, 3.45).rotation.x = -0.45;
  box(p, port, 0, 6.09, -3, 0.18, 0.13, 0.18);
  glow(p, 0xff4920, 0, 6.1, -3, 1.1);
}

export function apron(k, seed) {
  const { root, box, orb, sign, lit, glow, tube, shadow } = k;
  const light = lit(0xffdf9c),
    ice = lit(0xc0edff),
    white = lit(0xedf2fd);
  let n = seed;
  const rand = () => (n = (Math.imul(n, 1664525) + 1013904223) >>> 0) / 4294967296;
  for (let i = 0; i < 67; i++) {
    const h = 2 + rand() ** 2 * 26;
    box(root, 0x58657a, (rand() - 0.5) * 550, h / 2, -190 - rand() * 90, 9 + rand() * 27, h, 18);
  }
  // Terminal, glass mullions, departure signage and illuminated jetways.
  box(root, glass, 0, 6, -77, 212, 12, 28);
  box(root, 0x788899, 0, 12.2, -77, 217, 1, 32);
  for (let i = -100; i <= 100; i += 4) {
    box(root, 0x4c5a72, i, 6, -62.9, 0.22, 12, 0.31);
    for (let j = 0; j < 2; j++) {
      box(
        root,
        rand() > 0.42 ? light : ice,
        i + 1.9,
        5.85 + 4.3 * j,
        -62.93,
        3.45,
        rand() * 0.95 + 0.42,
        0.075
      );
    }
    box(root, 0xafb8bd, i, 12.9, -77, 0.15, 0.44, 31);
  }
  for (let j = 0; j < 3; j++) box(root, 0xbdcad5, 0, 2.8 + j * 4, -62.5, 212, 0.32, 1.5);
  sign(root, 'AIRPORT  ·  T2', -13, 15, -62, 38, 7);
  for (const [i, x] of [-50, 1, 54].entries()) {
    const z = [-28, -28, -37][i];
    aircraft(k, x, z, [0x2564a0, paint, 0x1c5670][i], [0.15, -0.17, 0.12][i]);
    box(root, 0x9caebe, x - 7, 4.5, -53, 4, 3, 20);
    box(root, light, x - 7, 4.5, -42.94, 3.9, 0.38, 0.04);
    box(root, 0xd7e0ec, x - 4.5, 4.55, z - 14, 6, 3, 3.5);
    box(root, 0x63788a, x - 7, 2.4, z - 14, 0.5, 4.8, 0.5);
    sign(root, 'T2 · 0' + (i + 1), x - 8, 9, -61, 8, 3, '#ffd483', '#172738');
    box(root, 0xf3ab4d, x, 0.02, -33, 0.2, 0.018, 36);
    for (const s of [-1, 1]) {
      box(root, 0xedecdd, x + s * 19, 0.022, -39, 0.16, 0.02, 43);
      box(root, 0xcc603d, x + s * 19.4, 0.022, -39, 0.19, 0.02, 43);
    }
    shadow(root, x - 8, -41, 16, 23);
  }
  // Control tower and ground operations.
  const tx = -83,
    tz = -43;
  tube(root, 0x8e9aaa, tx, 15, tz, 3.1, 30);
  for (const [y, w, h, c] of [
    [27, 5, 2, ivory],
    [29, 7, 0.5, charcoal],
    [31, 6.5, 4, glass],
    [32, 6.6, 0.39, ice],
    [33.25, 7.3, 0.37, white],
    [34, 6.9, 0.96, charcoal],
    [38, 0.14, 8, ivory],
  ])
    tube(root, c, tx, y, tz, w, h);
  orb(root, ivory, tx + 2, 35, tz, 1.5, 1.5, 1.5);
  glow(root, 0xff683d, tx, 42, tz, 3);
  for (const [x, z] of [
    [-66, -7],
    [28, -19],
    [84, 4],
    [-25, -11],
    [-86, 35],
    [48, 42],
  ]) {
    tube(root, 0x667689, x, 8, z, 0.15, 16);
    box(root, charcoal, x, 16, z, 3.6, 0.7, 0.6);
    for (let i = -1; i <= 1; i++) {
      box(root, white, x + 1.1 * i, 16, z + 0.4, 0.94, 0.54, 0.24);
      glow(root, 0xffedc7, x + 1.1 * i, 16, z + 0.55, 3.5);
    }
  }
  for (let i = 0; i < 75; i++) {
    const x = rand() * 180 - 90,
      z = 48 + rand() * 21;
    if (i % 2) box(root, 0x626f7c, x, 0.58, z, 2, 1.16, 3);
    else {
      box(root, 0x9aa9b8, x, 0.78, z, 4, 1.56, 2);
      box(root, rand() > 0.5 ? paint : glass, x + 0.9, 1.3, z, 1.65, 0.74, 2.03);
    }
    shadow(root, x, z, 8, 5);
  }
  for (let i = -18; i <= 18; i++) {
    box(root, 0xaaaaa4, i * 6, 0.018, 40, 0.15, 0.018, 7.2);
    box(root, ice, i * 6, 0.14, -4.95, 0.21, 0.11, 0.19);
  }
}

export function tug(k, id) {
  const { root, box, tube, sign, lit, shadow, glow, group } = k;
  const car = group(root),
    trim = id === 1 ? 0x13dab3 : amber;
  box(car, charcoal, 0, 0.53, 0, 3.8, 0.56, 1.92);
  box(car, trim, 0, 0.94, 0, 3.9, 0.55, 2);
  box(car, ivory, 0.56, 1.55, 0, 1.92, 1.31, 1.9);
  box(car, glass, 0.6, 1.65, 0, 1.94, 0.76, 1.96);
  box(car, ivory, 0.58, 2.13, 0, 2.16, 0.17, 2);
  box(car, glass, -1.21, 1.19, 0, 1.31, 0.16, 1.82);
  box(car, lit(0x22ffe5), 0.56, 2.28, 0, 0.87, 0.11, 0.71);
  for (const s of [-1, 1]) {
    box(car, lit(0xff572d), -1.97, 0.99, s * 0.7, 0.09, 0.17, 0.42);
    box(car, lit(0xfffada), 1.99, 0.92, s * 0.64, 0.1, 0.22, 0.54);
    glow(car, 0xffecbd, 2.01, 0.92, s * 0.64, 1.6);
    for (const x of [-1.25, 1.24]) {
      tube(car, charcoal, x, 0.46, s * 0.91, 0.41, 0.33).rotation.z = Math.PI / 2;
      tube(car, 0x98aaba, x, 0.46, s * 1.08, 0.24, 0.06).rotation.z = Math.PI / 2;
    }
    sign(
      car,
      String(id).padStart(2, '0'),
      -0.9,
      0.95,
      s * 1.016,
      0.91,
      0.46,
      '#12202b',
      '',
      (s * Math.PI) / 2
    );
  }
  shadow(car, 0, 0, 8, 5);
  return car;
}
