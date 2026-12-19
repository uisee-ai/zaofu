// One offline board session. No paths, programs, URLs or JavaScript come from the model.
const fs = require('node:fs');
const http = require('node:http');
const {execFile} = require('node:child_process');
const {promisify} = require('node:util');
const execute = promisify(execFile);
const {createHash} = require('node:crypto');
const {createInterface} = require('node:readline');
const {join} = require('node:path');
let metricsProbe = null;
try { metricsProbe = require(join(__dirname, 'browser_metrics_probe.js')); } catch { metricsProbe = null; }


let peak=0;
const monitor=setInterval(()=>{
  try {
    const memory=Number(fs.readFileSync('/sys/fs/cgroup/memory.current','utf8'));
    if(memory>0 && !process.env.ZF_BROWSER_CHROME)peak=Math.max(peak,memory);
  } catch { /* The runtime may not expose cgroup memory. */ }
},100);
monitor.unref();
// Bound each write below the capacity of container attach buffers. One
// acknowledgement per chunk keeps large recordings out of the command stream.
const lines = createInterface({input: process.stdin})[Symbol.asyncIterator]();
async function output(data) {
  const frame = JSON.stringify(data);
  const chunk = 4090;
  let offset = 0;
  while (frame.length - offset > chunk) {
    console.log('+' + frame.slice(offset, offset + chunk));
    if ((await lines.next()).value !== 'ack') throw Error('Incomplete media transfer');
    offset += chunk;
  }
  console.log('=' + frame.slice(offset));
}
const temp = fs.mkdtempSync('/tmp/zfb-');
const env = {
  PATH: temp+':'+process.env.PATH, HOME: temp, TMPDIR: temp, LANG: 'C.UTF-8',
  AGENT_BROWSER_NO_VERSION_CHECK: '1', AGENT_BROWSER_DEFAULT_TIMEOUT: '6500',
  AGENT_BROWSER_ALLOWED_DOMAINS: '127.0.0.1,sandbox',
  AGENT_BROWSER_IDLE_TIMEOUT_MS: '90000', AGENT_BROWSER_SOCKET_DIR: temp,
};
if(process.env.ZF_BROWSER_FFMPEG)fs.symlinkSync(process.env.ZF_BROWSER_FFMPEG, join(temp,'ffmpeg'));
const call = async (bin, args, timeout = 15000) =>
  (await execute(bin, args, {env, cwd:temp, timeout, maxBuffer:2*1024*1024})).stdout.trim();
const ab = async (...args) => {
  const value = JSON.parse(await call('agent-browser', ['--session', temp.slice(5), '--json', ...args]));
  if (!value.success) throw Error('Action refused');
  return value.data;
};
const video = join(temp,'run.webm');
let page, browser, context, server, recording=false, closed=false, isPW, input, base, url;
const inputs = [['验证工单筛选','林'],['验证状态变更','王']];
const observation = `(() => {
  const owner=document.getElementById('by-owner'), status=document.getElementById('by-status');
  if(!owner || !status || !status.options.length) return null;
  return {owner:owner.value,status:status.value,items:document.querySelectorAll('#list li').length,
    visible:[...document.querySelectorAll('#list li')].map(item=>[
      item.querySelector('strong')?.textContent,item.querySelector('span')?.textContent,
      item.querySelector('select')?.value]),
    stored:localStorage.getItem('zao-test.items.v1'), origin:location.origin};
})()`;
async function start() {
  isPW = input.engine === 'playwright';
  let sandbox,version,chrome;
  if(isPW) {
    const pw = require('playwright');
    version = require('playwright/package.json').version;
    browser = await pw.chromium.launch({channel:'chromium', chromiumSandbox:true, env});
    chrome = browser.version();
    const probe = await browser.newPage();
    await probe.goto('chrome://sandbox/');
    sandbox = await probe.locator('body').innerText();
    await probe.close();
  } else {
    version = await call('agent-browser', ['--version']);
    const bin = process.env.ZF_BROWSER_CHROME || require('playwright').chromium.executablePath();
    chrome = await call(bin,['--version']);
    // Some CLI builds append a sandbox opt-out inside containers. Never pass it to Chrome.
    env.ZF_CHROME = bin;
    // The container's writable tmpfs is deliberately non-executable.
    env.AGENT_BROWSER_EXECUTABLE_PATH = join(__dirname, 'browser_chrome.sh');
    await ab('open','chrome://sandbox/');
    sandbox = (await ab('get','text','body')).text;
  }
  if (!/Seccomp-BPF sandbox\s+Yes/i.test(sandbox) || !/PID namespaces\s+Yes/i.test(sandbox))
    throw Error('Browser sandbox is unavailable');
  server = http.createServer((req,res)=>{
    const entry = input.journey?.entry || 'index.html';
    const key = req.url === '/' ? entry : req.url.slice(1);
    if(req.method !== 'GET' || !Object.hasOwn(input.files,key)){
      res.writeHead(404);res.end();return;
    }
    res.writeHead(200,{'content-type':(key === entry?'text/html':key.endsWith('.css')?'text/css':'text/javascript')+'; charset=utf-8',
      'content-security-policy':"default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
      'cache-control':'no-store'});
    res.end(Buffer.from(input.files[key],'base64'));
  });
  await new Promise(ok=>server.listen(0,'127.0.0.1',ok));
  url='http://127.0.0.1:'+server.address().port;
  if(isPW) {
    context=await browser.newContext({viewport:{width:1120,height:620},serviceWorkers:'block',
      ...(input.recording !== 'off'?{recordVideo:{dir:temp,size:{width:1120,height:620}}}:{})});
    await context.route('**/*',r=>r.request().url().startsWith(url+'/')?r.continue():r.abort());
    page=await context.newPage();
    page.setDefaultTimeout(6500);
    await page.goto(url,{waitUntil:'domcontentloaded'});
  } else {
    await ab('set','viewport','1120','620');
    await ab('open',url);
    if(input.recording !== 'off'){
      await ab('record','start',video);
      recording=true;
    }
  }
  if(input.journey)return {status:'ready',version,chrome,sandbox:true};
  const first=await observe();
  if(first.items || first.stored)throw Error('A clean session is required');
  return {status:'ready',version,chrome,sandbox:true};
}

async function observe(){
  const record = isPW ? await page.evaluate(observation) : (await ab('eval',observation)).result;
  if(!record || record.origin!==url) throw Error('Board modules unavailable');
  return record;
}
async function capture(){
  const path=join(temp,'frame.png');
  if(isPW)await page.screenshot({path});else await ab('screenshot',path);
  const png=fs.readFileSync(path);
  if(png.length>1200000 || png.length<500)throw Error('Invalid frame');
  return png.toString('base64');
}

async function staticStep(op, click, fill){
  const {action,selector,value}=input.journey.steps[Number(op.slice(-1))-1];
  const inspect=async()=>{
    const probe=`(() => {
      const el=document.querySelector(${JSON.stringify(selector||'body')});
      return {origin:location.origin, visible:!!el?.checkVisibility({opacityProperty:true,visibilityProperty:true}),
        text:(el?.innerText||'').trim().slice(0,100), sensitive:el?.type==='password'||el?.type==='file'};
    })()`;
    const row=isPW ? await page.evaluate(probe) : (await ab('eval',probe)).result;
    if(row.origin!==url || row.sensitive)throw Error('Unexpected document or input');
    return row;
  };
  const before=await inspect();
  if(action==='click' && before.visible)await click(selector);
  if(action==='fill' && before.visible)await fill(selector,value);
  if(action==='reload'){
    if(isPW)await page.reload({waitUntil:'domcontentloaded'});else await ab('reload');
  }
  let row=await inspect();
  if(action==='expect'){
    for(let n=0;n<8 && (!row.visible || row.text!==value);n++){
      await new Promise(resolve=>setTimeout(resolve,150));
      row=await inspect();
    }
  }
  const matched=action==='expect' && row.visible && row.text===value;
  const ok=action==='expect'?matched:action==='reload'||before.visible;
  const png=await capture();
  const uiMetrics = input.collect_ui_metrics && metricsProbe
    ? await metricsProbe.evaluateUiMetrics(expr => isPW ? page.evaluate(expr) : ab('eval', expr).then(r => r.result))
    : undefined;
  return {op,action,ok,matched,items:row.visible?1:0,owner:'',status:'',
    ...(uiMetrics ? {uiMetrics} : {}),
    dataHash:createHash('sha256').update(Buffer.from(png,'base64')).digest('hex'),png};
}

async function act(op) {
  if (op === 'ui_probe') {
    const uiMetrics = metricsProbe
      ? await metricsProbe.evaluateUiMetrics(expr => isPW ? page.evaluate(expr) : ab('eval', expr).then(r => r.result))
      : { status: 'unknown', failure_stage: 'browser_probe', exception_type: 'ProbeUnavailable', metrics: {}, issues: [] };
    const png = await capture();
    return {
      op,
      ok: uiMetrics.status === 'ok',
      uiMetrics,
      items: 0,
      owner: '',
      status: uiMetrics.status,
      dataHash: createHash('sha256').update(Buffer.from(png, 'base64')).digest('hex'),
      png,
    };
  }
  const click = selector=> isPW ? page.locator(selector).click() : ab('click',selector);
  const fill = (selector,v)=>isPW ? page.locator(selector).fill(v) : ab('fill',selector,v);
  const select = (selector,v)=>isPW ? page.locator(selector).selectOption({label:v}) : ab('select',selector,v);
  if(input.journey)return staticStep(op,click,fill);
  if(op==='create'){
    await fill('#title','验证持久化');await fill('#owner','林');await click('#create button');
  } else if(op==='edit'){
    await select('#list li:first-child select','已完成');
  } else if(op==='seed'){
    for(const [title,owner] of inputs){
      await fill('#title',title);await fill('#owner',owner);await click('#create button');
    }
    await select('#list li:nth-child(2) select','处理中');
  } else if(op==='filter'){
    await select('#by-owner','林');await select('#by-status','待处理');
  } else if(op==='clear'){
    await click('#clear');
  } else if(op==='reload'||op==='refresh'){
    if(isPW)await page.reload({waitUntil:'domcontentloaded'});else await ab('reload');
  } else throw Error('Unsupported board operation');
  const row=await observe();
  const rows=JSON.parse(row.stored||'[]');
  const filtered=op==='filter';
  const expected=rows.length===2 && rows.every((r,i)=>r.id && r.title===inputs[i][0] &&
    r.owner===inputs[i][1] && r.status===(i?'处理中':'待处理')) && rows[0].id!==rows[1].id;
  if(op==='seed')base=row.stored;
  const displayed = row.visible.every(([title,owner,status],i)=>
    title===rows[i]?.title && owner===rows[i]?.owner && status===rows[i]?.status);
  let ok=expected && displayed && base===row.stored && row.items===(filtered?1:2) &&
    row.owner===(filtered?'林':'') && row.status===(filtered?'待处理':'');
  const ticket={};
  if(op==='create')base=rows[0];
  if(typeof base==='object' && base){
    const edited=op==='edit'||op==='reload';
    const current=rows[0]||{};
    const status=edited?'已完成':'待处理';
    ok=typeof base.id==='string' && !!base.id && current.id===base.id &&
      current.title==='验证持久化' && current.owner==='林' && current.status===status &&
      rows.length===1 && row.items===1 && displayed && !row.owner && !row.status &&
      JSON.stringify({...current,status:'待处理'})===JSON.stringify(base);
    ticket.ticket_id_hash=createHash('sha256').update(String(current.id||'')).digest('hex');
    ticket.ticket_status=['待处理','处理中','已完成'].includes(current.status)?current.status:'other';
  }
  return {op,ok,...ticket,items:row.items,owner:row.owner==='林'?'林':row.owner?'other':'',
    status:row.status==='待处理'?'待处理':row.status?'other':'',
    dataHash:createHash('sha256').update(row.stored||'').digest('hex'),
    png:await capture()};
}
async function finish(failed) {
  let path=video;
  if(isPW && context) {
    const handle=page?.video();
    await context.close();
    if(handle)path=await handle.path();
  }
  if(recording){await ab('record','stop');recording=false;}
  const keep=input.recording==='always'||(failed && input.recording==='on_failure');
  if(keep && fs.existsSync(path) && fs.statSync(path).size<=4*1024*1024) {
    await call('ffmpeg',['-nostdin','-v','error','-xerror','-i',path,'-f','null','-']);
    return fs.readFileSync(path).toString('base64');
  }
  if (keep) throw Error('Recording unavailable');
  return '';
}
async function shutdown(){
  if(closed)return;
  closed=true;
  try {
    if(isPW)await browser?.close();
    else if(env.AGENT_BROWSER_EXECUTABLE_PATH)await ab('close');
  } finally {
    server?.close();
    fs.rmSync(temp,{recursive:true,force:true});
  }
}
async function main(){
  let action=false;
  try {
    for await(const line of lines){
      if(!input){
        input=JSON.parse(line);
        await output(await start());continue;
      }
      action=true;
      const step=await act(line);
      if(!step.ok || line==='reload' || line==='step4' || line==='ui_probe'){
        try{step.video=await finish(!step.ok);}catch(e){step.mediaError=true;}
        await shutdown();
        step.cgroupSampleMax=peak;
        step.driverMaxRssKb=process.resourceUsage().maxRSS;
        await output(step);
        await lines.next();
        break;
      }
      await output(step);
    }
  } catch(e){
    const reason=e.message.includes('sandbox')?'sandbox':e.code==='ENOENT'?'dependency':'runner';
    console.error(String(e.message).slice(0,220));
    await output({status:action?'unconfirmed':'blocked',reason});
  } finally {await shutdown();}
}
process.once('SIGTERM',()=>shutdown().finally(()=>process.exit(1)));
main().catch(()=>process.exitCode=1);
