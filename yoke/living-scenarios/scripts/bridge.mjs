// Illustrative longitudinal traffic. A car's coordinate is its front bumper.
// The two city-bound lanes share a virtual stop line. Units are metres and seconds.
export const HZ = 30, STOP = 144, LANES = [2.2, 6.1, -2.2, -6.1];
export function rng(seed) {
  let state = seed >>> 0;
  return () => {
    state = (Math.imul(1664525, state) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}
function vehicle(seed, lane, n, d) {
  const r = rng(seed + lane * 19837 + Math.imul(n, 602971));
  const truck = r() < 0.155;
  const desired = (truck ? 14 : 16) + r()*3;
  return {n, lane, d, v: 12.7, a: 0, desired, length: truck ? 8.6 : 4.6,
    body: Math.floor(r()*6), gap: 0.96 + r()*0.32};
}
export function init(seed) {
  const lanes = LANES.map((_, lane) => {
    const r = rng(seed + lane*8765);
    const cars = [];
    let pos = (lane < 2 ? 970 : -100) - r()*21;
    const end = lane < 2 ? -145 : 970;
    const sign = lane < 2 ? 1 : -1;
    for (let i=0; (pos-end)*sign>0; i++) {
      cars.push(vehicle(seed,lane,i,pos));
      pos -= sign*(20+r()*10);
    }
    return {cars, serial:cars.length, waiting:0, next:0};
  });
  return {seed, tick:0, lanes, passed:0, closed:false};
}
export function step(world, closed) {
  world.closed = closed;
  for (let l=0;l<4;l++) {
    const lane = world.lanes[l], cars = lane.cars;
    const sign = l<2 ? 1 : -1, entry = l<2 ? -145 : 970;
    if (world.tick >= lane.next) {
      lane.waiting++;
      const r = rng(world.seed+Math.imul(world.tick, 71)+l*927);
      lane.next = world.tick + Math.round((1.56+0.75*r())*HZ);
    }
    const tail = cars[cars.length-1];
    if (lane.waiting && (!tail || (tail.d-entry)*sign-tail.length>17)) {
      cars.push(vehicle(world.seed,l,lane.serial++,entry));
      lane.waiting--;
    }
    for (let i=cars.length-1; i>=0; i--) {
      const c=cars[i], front=cars[i-1];
      let distance=front ? sign*(front.d-c.d)-front.length : Infinity;
      let speed=front ? front.v : c.v;
      if (closed && l<2 && c.d<STOP && STOP-c.d<distance) {
        distance = STOP-c.d;
        speed = 0;
      }
      const desiredGap=2+Math.max(0,c.v*c.gap+c.v*(c.v-speed)/(2*Math.sqrt(2.2*3.1)));
      const accel=2.2*(1-(c.v/c.desired)**4-(desiredGap/Math.max(0.05,distance))**2);
      const v=Math.max(0,c.v+Math.max(-7,accel)/HZ);
      // A hard constraint also covers a new stop signal just ahead of a bumper.
      const maxStep=Math.max(0,distance-0.02);
      const dx=Math.min((v+c.v)/(2*HZ),maxStep);
      if (l<2 && c.d<STOP && c.d+dx>=STOP) world.passed++;
      const nextSpeed=dx>=maxStep ? 0 : v;
      c.a=(nextSpeed-c.v)*HZ;
      c.v=nextSpeed;
      c.d+=sign*dx;
    }
    while (cars.length && (l<2 ? cars[0].d>980 : cars[0].d < -150)) cars.shift();
  }
  world.tick++;
}
export function stats(world) {
  let slow=0, visible=0;
  for(const lane of world.lanes.slice(0,2)) for (const c of lane.cars) {
    if(c.d<0 || c.d>STOP) continue;
    visible++;
    if(c.v<2) slow++;
  }
  return {tick:world.tick, slow, visible, passed:world.passed};
}
