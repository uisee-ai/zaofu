import fs from 'node:fs'
import path from 'node:path'
import os from 'node:os'
import assert from 'node:assert/strict'
import {spawnSync} from 'node:child_process'
import {fileURLToPath} from 'node:url'
const p=fs.mkdtempSync(path.join(os.tmpdir(),'living-eval-'))
try{
 const run=(cmd,args)=>spawnSync(cmd,args,{cwd:p})
 assert.equal(run('ffmpeg',['-v','error','-f','lavfi','-i','testsrc2=s=256x144:r=12:d=1','-c:v','libx264','f.mp4']).status,0)
 function check(cfg,script='visual-check'){
  fs.writeFileSync(path.join(p,'task.json'),JSON.stringify(cfg))
  return run(process.execPath,[fileURLToPath(new URL('../../scripts/'+script+'.mjs',import.meta.url)),'task.json']).status
 }
 const c={video:'f.mp4',width:256,height:144,seconds:1,fps:12,requireMotion:true,constantRate:true,maxRepeatedFrames:0}
 assert.equal(check(c),0)
 assert.notEqual(check({...c,seconds:2}),0)
 assert.notEqual(check({anchors:[{name:'bad',expected:[.4],observed:[.1],tolerance:.05}]}),0)
 assert.notEqual(check({materials:[{surface:'car'}]}),0)
 const a={file:'f.mp4',license:'local fixture',source:'testsrc2',author:'test',changes:'encode'}
 assert.equal(check({assets:[a]},'asset-audit'),0)
 assert.notEqual(check({assets:[{...a,sha256:'bad'}]},'asset-audit'),0)
 assert.equal(run('ffmpeg',['-v','error','-f','lavfi','-i','color=c=gray:s=256x144:r=12:d=1','-c:v','libx264','still.mp4']).status,0)
 assert.notEqual(check({...c,video:'still.mp4',requireMotion:false}),0)
 assert.equal(check({...c,video:'still.mp4',requireMotion:false,maxRepeatedFrames:11}),0)
 assert.notEqual(check({...c,video:'still.mp4',maxRepeatedFrames:11}),0)
 assert.notEqual(check({...c,fps:24}),0)
 console.log('10 fixture assertions passed')
}finally{fs.rmSync(p,{recursive:true,force:true})}
