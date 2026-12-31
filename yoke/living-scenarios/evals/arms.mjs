// Generate a local, reproducible review order. Keep the answer key with the study owner.
import fs from 'node:fs'
import path from 'node:path'
import assert from 'node:assert/strict'
import {fileURLToPath} from 'node:url'
import {createHash} from 'node:crypto'
const spec=JSON.parse(fs.readFileSync(fileURLToPath(new URL('./scenarios.json',import.meta.url))))
const [out,salt]=process.argv.slice(2)
assert(out&&salt,'usage: node evals/arms.mjs NEW_DIRECTORY PRIVATE_RUN_ID')
const blind=[],key=[]
const arms=['previous-skill','proof-instruction-only','full-skill']
for(const task of spec.cases){
 for(const seed of spec.seeds){
  const run=task.id+'-'+seed
  const rank=a=>createHash('sha256').update(JSON.stringify([salt,run,a])).digest('hex')
  const order=arms.slice().sort((a,b)=>rank(a).localeCompare(rank(b)))
  order.forEach((arm,i)=>{
   const id=run+'-'+'ABC'[i]
   blind.push({id,prompt:task.prompt,seed,checks:task.checks,defects:[],actionVisible:null,realismNotes:null,preferred:null})
   key.push({id,arm,prompt:task.prompt,seed,assetPack:task.assets,renderer:task.renderer,limits:spec.limits,output:null,elapsed:null,failedTools:[]})
  })
 }
}
assert.equal(new Set(blind.map(b=>b.id)).size,blind.length)
fs.mkdirSync(out)
for(const [name,rows] of [['review',blind],['private',key]])fs.writeFileSync(path.join(out,name+'.json'),JSON.stringify(rows,null,2)+'\n')
console.log('Planned assignments',key.length,'Completed reviews',0)
