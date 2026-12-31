import {readFileSync} from "node:fs";
import {pathToFileURL} from "node:url";
import {init,step,stats,HZ} from "./bridge.mjs";
export function replay(p,check=()=>{}) {
  if(!p || Object.keys(p).sort().join()!=="events,seconds,seed" ||
    !Number.isInteger(p.seed)||p.seed<1||p.seed>999999||
    !Number.isInteger(p.seconds)||p.seconds<1||p.seconds>300||
    !Array.isArray(p.events)||p.events.length>32) throw Error("Invalid scenario");
  let prev=-1, closed=false;
  for (const e of p.events) {
    if(!e || Object.keys(e).sort().join()!=="closed,tick"||
      !Number.isInteger(e.tick)||e.tick<=prev||e.tick>=p.seconds*HZ||
      typeof e.closed!=="boolean"||e.closed===closed) throw Error("Invalid gate transition");
    prev=e.tick; closed=e.closed;
  }
  const base=init(p.seed), branch=init(p.seed);
  let index=0;
  // Apply a gate transition at its timestamp, before the next integration step.
  function applyEvent() {
    if(p.events[index]?.tick===branch.tick) branch.closed=p.events[index++].closed;
  }
  applyEvent();
  const readings=[];
  for(let t=0; t<p.seconds*HZ; t++) {
    step(branch,branch.closed); step(base,false);
    applyEvent();
    check(branch,base);
    if((t+1)%HZ===0) readings.push({second:(t+1)/HZ, closed:branch.closed, slow:stats(branch).slow,
      passed:branch.passed, reference:base.passed, deficit:base.passed-branch.passed});
  }
  return readings;
}
if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  const source=process.argv[2]==="-"?0:(process.argv[2]||new URL('../references/bridge.json',import.meta.url));
  const p=JSON.parse(readFileSync(source,'utf8'));
  console.table(replay(p).filter(r=>r.second%5===0||r.second===p.seconds));
}
