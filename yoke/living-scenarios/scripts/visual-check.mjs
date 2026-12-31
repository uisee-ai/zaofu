// Mechanical evidence only. A small luma difference does not imply realism.
import {spawnSync} from 'node:child_process'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
const file=path.resolve(process.argv[2]),config=JSON.parse(fs.readFileSync(file))
for(const a of config.anchors||[]){
 assert(a.name&&a.expected.length>0&&a.observed.length===a.expected.length)
 a.expected.forEach((v,i)=>assert(Number.isFinite(v)&&Number.isFinite(a.observed[i])&&Math.abs(v-a.observed[i])<=a.tolerance,a.name+' component '+i))
}
if(config.materials?.length){
 for(const a of config.materials)assert(a.surface&&a.problem&&a.variant&&a.observation&&['open','verified','rejected'].includes(a.status),'material record')
}
if(config.video){
 for(const k of ['width','height','seconds','fps'])assert(Number.isFinite(config[k])&&config[k]>0,k)
 const media=path.resolve(path.dirname(file),config.video)
 const run=(prog,args)=>{const r=spawnSync(prog,args,{maxBuffer:64*1024*1024});assert.equal(r.status,0,r.error?.message||r.stderr?.toString());return r.stdout}
 const p=JSON.parse(run('ffprobe',['-v','error','-show_streams','-select_streams','v:0','-of','json',media])).streams[0]
 const [n,d]=p.avg_frame_rate.split('/').map(Number)
 assert(Math.abs(n/d-config.fps)<.001)
 assert.equal(p.width,config.width);assert.equal(p.height,config.height)
 const data=run('ffmpeg',['-v','error','-i',media,'-map','0:v:0','-vf','scale=128:72','-fps_mode','passthrough','-f','rawvideo','-pix_fmt','gray','pipe:1'])
 const size=128*72,count=data.length/size
 assert.equal(count,Math.round(config.seconds*config.fps))
 if(config.constantRate){
  const frames=JSON.parse(run('ffprobe',['-v','error','-select_streams','v:0','-show_frames','-show_entries','frame=best_effort_timestamp_time','-of','json',media])).frames
  assert.equal(frames.length,count)
  const first=Number(frames[0].best_effort_timestamp_time)
  for(const [i,f] of frames.entries())assert(Math.abs(Number(f.best_effort_timestamp_time)-first-i/config.fps)<.002,'irregular frame time at '+i)
 }
 const diff=[]
 for(let frame=0;frame<count;frame++){
  let sum=0,delta=0
  for(let j=0;j<size;j++){
   const k=frame*size+j;sum+=data[k]
   if(frame)delta+=Math.abs(data[k]-data[k-size])
  }
  assert(sum>size&&sum<254*size,'blank or clipped at '+frame)
  if(frame)diff.push([frame,delta/size])
 }
 const ranked=diff.slice().sort((a,b)=>b[1]-a[1])
 console.log({count,seconds:count*d/n,largestChanges:ranked.slice(0,5),identicalDownsamples:diff.filter(x=>!x[1]).length})
 if(config.maxRepeatedFrames!=null){
  let run=0
  for(const [i,change] of diff){
   run=change===0?run+1:0
   assert(run<=config.maxRepeatedFrames,'repeated frame near '+i)
  }
 }
 if(config.requireMotion)assert(diff.some(x=>x[1]>.1),'no motion')
}else assert(config.anchors?.length||config.materials?.length)
console.log('Evidence structure checked. Review the actual images and motion independently.')
