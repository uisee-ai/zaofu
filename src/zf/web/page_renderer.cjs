// One disposable, offline Chromium. Only the explicitly supplied service files exist here.
const { chromium } = require('playwright');
const fs = require('node:fs');
const { html, assets, crop } = JSON.parse(fs.readFileSync(0, 'utf8'));
const origin = 'http://preview.invalid';
const viewport = {width: 1024, height: 720};

async function render(browser) {
  const page = await browser.newPage({viewport, serviceWorkers: 'block'});
  let blocked = 0;
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url());
    if (req.method() === 'GET' && url.origin === origin && !url.search && !url.hash) {
      if (url.pathname === '/' && req.isNavigationRequest() && req.frame() === page.mainFrame()) {
        return route.fulfill({body: html, contentType: 'text/html; charset=utf-8'});
      }
      const asset = assets[url.pathname];
      if (asset) return route.fulfill({body: asset.body, contentType: asset.media});
    }
    blocked++;
    return route.abort();
  });
  await page.goto(origin, {timeout: 5000, waitUntil: 'networkidle'});
  if (page.url() !== origin + '/') throw Error('navigation');
  const entries = await page.evaluate(() => {
    const sensitive = /password|passwd|authorization|bearer|secret|cookie|credential|api[ _-]?key|token|session[_-]?id|private[ _-]?key|登录|密码|令牌|验证码|\S+@\S+\.\S+|\d{12,}|[a-zA-Z0-9_-]{32,}/i;
    const nodes = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const result = [];
    for (let node = nodes.nextNode(); node && result.length < 400; node = nodes.nextNode()) {
      const el = node.parentElement;
      if (!el || el.closest('script,style,template,noscript,input,form,select,textarea,iframe,svg,[hidden],[aria-hidden=true],[contenteditable]')) continue;
      const text = node.data.trim().replace(/\s+/g, ' ');
      if (!text || text.length > 360 || sensitive.test(text) || /https?:|[?&]\w+=/.test(text)) continue;
      const path = [];
      for (let p = el; p && path.length < 64; p = p.parentElement) {
        const id = p.dataset.testid || p.id;
        if (sensitive.test(id + ' ' + p.className)) { path.length = 0; break; }
        const anchor = /^[a-zA-Z][\w-]{0,47}$/.test(id) ? '#' + id :
          ':nth-of-type(' + (Array.from(p.parentElement?.children || [p]).filter(x => x.tagName === p.tagName).indexOf(p) + 1) + ')';
        path.unshift(p.localName + anchor);
      }
      if (!path.length) continue;
      const style = getComputedStyle(el);
      if (style.visibility !== 'visible' || !el.checkVisibility({opacityProperty: true})) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const r = range.getBoundingClientRect();
      const x = Math.max(0, Math.floor(r.x)), y = Math.max(0, Math.floor(r.y));
      const width = Math.min(1024 - x, Math.ceil(r.right) - x + 2);
      const height = Math.min(2400 - y, Math.ceil(r.bottom) - y + 2);
      if (width < 2 || height < 2) continue;
      const target = '/' + path.join('/') + '/text:' + Array.from(el.childNodes).indexOf(node);
      const container = el.closest('section,article,li,tr,main') || el.parentElement;
      const context = Array.from(container?.querySelectorAll('h1,h2,h3,th,label') || [])
        .filter(x => !x.contains(el)).slice(0,4).map(x => x.innerText).join('|');
      result.push({text, target, context, x, y, width, height, color: style.color,
        background: style.backgroundColor, size: parseFloat(style.fontSize), weight: parseInt(style.fontWeight)});
    }
    return result;
  });
  await page.close();
  // Discard project code, graphics, inputs and generated content before capturing any pixels.
  const crypto = require('node:crypto');
  for (const e of entries) {
    e.anchor = crypto.createHash('sha256').update(String(e.context)).digest('hex');
    delete e.context;
  }
  const height = Math.max(viewport.height, ...entries.map(e => e.y + e.height + 8));
  const preview = await browser.newPage({viewport: {...viewport, height}});
  const visible = crop ? entries.filter(e => e.target === crop) : entries;
  await preview.evaluate(items => {
    for (const e of items) {
      const span = document.createElement('span');
      span.textContent = e.text;
      Object.assign(span.style, {position:'absolute', overflow:'hidden', left:e.x+'px', top:e.y+'px',
        width:e.width+'px', height:e.height+'px', fontSize:e.size+'px', fontWeight:String(e.weight),
        lineHeight:'1.05', fontFamily:'system-ui, sans-serif', color:e.color, backgroundColor:e.background});
      document.body.append(span);
    }
  }, visible);
  const box = crop && visible.length === 1 ? visible[0] : null;
  const clip = box ? {x: box.x, y: box.y, width: box.width, height: box.height} : undefined;
  const image = !crop || box ? (await preview.screenshot({clip})).toString('base64') : '';
  return {entries, image, width:viewport.width, height, blocked};
}

(async () => {
  const executablePath = '/ms-playwright/' + fs.readdirSync('/ms-playwright').find(x => /^chromium-\d+$/.test(x)) + '/chrome-linux/chrome';
  const browser = await chromium.launch({executablePath});
  try { process.stdout.write(JSON.stringify(await render(browser))); }
  finally { await browser.close(); }
})().catch(() => { process.exitCode = 1; });
