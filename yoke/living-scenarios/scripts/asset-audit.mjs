import fs from 'node:fs'
import path from 'node:path'
import {createHash} from 'node:crypto'
import assert from 'node:assert/strict'
const manifest=path.resolve(process.argv[2]),base=fs.realpathSync(path.dirname(manifest))
const {assets}=JSON.parse(fs.readFileSync(manifest))
assert(Array.isArray(assets)&&assets.length>0)
for(const a of assets){
 for(const k of ['file','author','source','license','changes'])assert(typeof a[k]==='string'&&a[k].trim(),k)
 const src=fs.realpathSync(path.resolve(base,a.file))
 assert(!path.relative(base,src).startsWith('..'+path.sep))
 const buf=fs.readFileSync(src),sha256=createHash('sha256').update(buf).digest('hex')
 assert(buf.length)
 if(a.sha256)assert.equal(sha256,a.sha256)
 const info={file:a.file,bytes:buf.length,sha256}
 if(/\.glb$/i.test(src)){
  assert.equal(buf.readUInt32LE(0),0x46546c67)
  assert.equal(buf.readUInt32LE(4),2)
  assert.equal(buf.readUInt32LE(8),buf.length)
  assert.equal(buf.readUInt32LE(16),0x4e4f534a)
  const m=JSON.parse(buf.toString('utf8',20,20+buf.readUInt32LE(12)))
  assert(m.meshes?.length>0)
  Object.assign(info,{meshes:m.meshes.length,materials:m.materials?.length||0,extensions:m.extensionsRequired||[],credit:m.asset.extras})
 }
 console.log(JSON.stringify(info))
}
