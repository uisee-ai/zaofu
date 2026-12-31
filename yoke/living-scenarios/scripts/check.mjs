import assert from "node:assert/strict";
import {replay} from "./replay.mjs";
import {HZ} from "./bridge.mjs";
for(const seed of [1,17,6307,7011,90037,999999]) {
  const run={seed,seconds:100,events:[{tick:5*HZ,closed:true},{tick:30*HZ,closed:false}]};
  let checked=0;
  const a=replay(run,(w,b)=>{
    if(w.tick<5*HZ) assert.deepEqual(w,b);
    if(w.tick===5*HZ) assert.deepEqual(w.lanes,b.lanes);
    assert.equal(w.closed,w.tick>=5*HZ && w.tick<30*HZ);
    for(const world of [w,b]) for(const [l,lane] of world.lanes.entries()) {
      const sign=l<2 ? 1:-1;
      lane.cars.forEach((v,i,cs)=>{
        assert(Number.isFinite(v.d)&&v.v>=0);
        if(i) assert(sign*(cs[i-1].d-v.d)>=cs[i-1].length);
        checked++;
      });
    }
  });
  assert.deepEqual(a,replay(run));
  if (seed===6307) {
    const short=replay({...run,events:[run.events[0],{tick:15*HZ,closed:false}]});
    assert.deepEqual(short.slice(0,14),a.slice(0,14));
    assert.deepEqual([short[29].slow,short[29].passed,a[29].slow,a[29].passed,a[29].reference],[7,19,31,6,30]);
  }
  assert(replay({...run,events:[]}).every(r=>r.deficit===0));
  assert(a.slice(5,30).every(r=>r.passed===a[4].passed));
  assert(a[29].slow>8 && a[29].deficit>0 && a[99].passed>a[29].passed);
  console.log({seed,checked,slow:a[29].slow,deficit:a[29].deficit,after:a[99].slow});
}
for(const e of [[{tick:0,closed:false}],[{tick:-1,closed:true}],[{tick:1,closed:true,unknown:1}],[{tick:1,closed:true},{tick:1,closed:false}]]){
  assert.throws(()=>replay({seed:1,seconds:10,events:e}));
}
for(const invalid of [{seed:0},{seconds:301},{events:[{tick:300,closed:true}]},{script:"noop"}]){
  assert.throws(()=>replay({seed:1,seconds:10,events:[],...invalid}));
}
