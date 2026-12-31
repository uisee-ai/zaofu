// Deterministic DOM layout & PAINTED occlusion probe (CD-04).
// Zero external dependencies; safe to run inside --network none Playwright containers.

const UI_METRICS_SNAPSHOT_EXPR = `(() => {
  const vw = window.innerWidth || document.documentElement.clientWidth || 0;
  const vh = window.innerHeight || document.documentElement.clientHeight || 0;

  function visibleRect(el) {
    if (!el || typeof el.getBoundingClientRect !== 'function') return null;
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') <= 0.01) {
      return null;
    }
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return null;
    let left = Math.max(0, r.left), top = Math.max(0, r.top);
    let right = Math.min(vw, r.right), bottom = Math.min(vh, r.bottom);
    let parent = el.parentElement;
    while (parent && parent !== document.documentElement) {
      const ps = window.getComputedStyle(parent);
      if (ps && /(hidden|clip|scroll|auto)/.test(ps.overflow + ' ' + ps.overflowX + ' ' + ps.overflowY)) {
        const pr = parent.getBoundingClientRect();
        left = Math.max(left, pr.left);
        top = Math.max(top, pr.top);
        right = Math.min(right, pr.right);
        bottom = Math.min(bottom, pr.bottom);
      }
      parent = parent.parentElement;
    }
    if (right - left < 1 || bottom - top < 1) return null;
    return { left, top, right, bottom, width: right - left, height: bottom - top };
  }

  const textBoxes = [];
  let occludedText = 0;
  let checkedText = 0;
  let tinyText = 0;
  let clippedText = 0;
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_ELEMENT);
  let node = walker.currentNode;
  while (node) {
    const tag = (node.tagName || '').toUpperCase();
    if (!['SCRIPT', 'STYLE', 'NOSCRIPT', 'META', 'LINK', 'HEAD'].includes(tag)) {
      const style = window.getComputedStyle(node);
      const directText = [...node.childNodes]
        .filter(c => c.nodeType === Node.TEXT_NODE)
        .map(c => (c.textContent || '').trim())
        .join(' ')
        .trim();
      const vis = visibleRect(node);
      if (directText && vis) {
        checkedText += 1;
        textBoxes.push({ el: node, rect: vis, text: directText.slice(0, 40) });
        const fs = parseFloat(style.fontSize || '14');
        if (fs > 0 && fs < 10) tinyText += 1;
        const cx = (vis.left + vis.right) / 2;
        const cy = (vis.top + vis.bottom) / 2;
        const hit = document.elementFromPoint(cx, cy);
        if (hit && hit !== node && !node.contains(hit) && !hit.contains(node)) {
          occludedText += 1;
        }
      }
      if (vis && /(hidden|clip)/.test((style.overflow || '') + ' ' + (style.overflowX || '') + ' ' + (style.overflowY || ''))) {
        if ((node.innerText || '').trim() && (node.scrollWidth > node.clientWidth + 2 || node.scrollHeight > node.clientHeight + 2)) {
          clippedText += 1;
        }
      }
    }
    node = walker.nextNode();
  }

  let textLineCollisions = 0;
  const limit = Math.min(textBoxes.length, 200);
  for (let i = 0; i < limit; i++) {
    for (let j = i + 1; j < limit; j++) {
      const a = textBoxes[i], b = textBoxes[j];
      if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
      const ox = Math.min(a.rect.right, b.rect.right) - Math.max(a.rect.left, b.rect.left);
      const oy = Math.min(a.rect.bottom, b.rect.bottom) - Math.max(a.rect.top, b.rect.top);
      if (ox > 4 && oy > 4) textLineCollisions += 1;
    }
  }

  let brokenImages = 0;
  for (const img of document.querySelectorAll('img')) {
    if (!img.complete || img.naturalWidth === 0) brokenImages += 1;
  }

  let blankCanvas = 0;
  for (const canvas of document.querySelectorAll('canvas')) {
    if (canvas.width <= 0 || canvas.height <= 0) continue;
    try {
      const ctx = canvas.getContext('2d');
      if (!ctx) continue;
      const sample = ctx.getImageData(0, 0, Math.min(canvas.width, 32), Math.min(canvas.height, 32)).data;
      let nonUniform = false;
      for (let k = 4; k < sample.length; k += 4) {
        if (sample[k] !== sample[0] || sample[k + 1] !== sample[1] || sample[k + 2] !== sample[2] || sample[k + 3] !== sample[3]) {
          nonUniform = true;
          break;
        }
      }
      if (!nonUniform) blankCanvas += 1;
    } catch { /* Tainted or WebGL canvas is ignored conservatively. */ }
  }

  const pageOverflow = (document.documentElement.scrollWidth || 0) > (vw + 2);
  const scrollHeight = document.documentElement.scrollHeight || 0;
  const paintedRatio = checkedText > 0 ? Number(((checkedText - occludedText) / checkedText).toFixed(4)) : 1.0;

  return {
    checked_text: checkedText,
    painted_ratio: paintedRatio,
    text_line_collisions: textLineCollisions,
    occluded_text: occludedText,
    broken_images: brokenImages,
    blank_canvas: blankCanvas,
    clipped_text: clippedText,
    tiny_text: tinyText,
    page_overflow: pageOverflow,
    scroll_height: scrollHeight,
  };
})()`;

async function evaluateUiMetrics(evalFn, options = {}) {
  const stabilityDelayMs = Number(options.stabilityDelayMs ?? 250);
  try {
    const first = await evalFn(UI_METRICS_SNAPSHOT_EXPR);
    let unstable = false;
    if (stabilityDelayMs > 0) {
      await new Promise(resolve => setTimeout(resolve, stabilityDelayMs));
      const second = await evalFn('document.documentElement.scrollHeight || 0');
      unstable = Math.abs(Number(second || 0) - Number(first.scroll_height || 0)) > 4;
    }
    const metrics = { ...first, unstable };
    const issues = [];
    if (metrics.text_line_collisions > 0) issues.push('text_line_collisions');
    if (metrics.occluded_text > 0) issues.push('occluded_text');
    if (metrics.broken_images > 0) issues.push('broken_images');
    if (metrics.blank_canvas > 0) issues.push('blank_canvas');
    if (metrics.clipped_text > 0) issues.push('clipped_text');
    if (metrics.tiny_text > 0) issues.push('tiny_text');
    if (metrics.page_overflow) issues.push('page_overflow');
    if (metrics.unstable) issues.push('unstable_layout');
    return {
      status: 'ok',
      metrics,
      issues,
      painted_ratio: metrics.painted_ratio,
    };
  } catch (err) {
    const name = String(err?.name || 'Error');
    const message = String(err?.message || err);
    return {
      status: 'unknown',
      failure_stage: 'browser_probe',
      exception_type: /Timeout/i.test(name + ' ' + message)
        ? 'TimeoutError'
        : /Target.*closed|Browser.*closed/i.test(name + ' ' + message)
          ? 'TargetClosedError'
          : name,
      error: message.slice(0, 300),
      metrics: {},
      issues: [],
    };
  }
}

module.exports = {
  UI_METRICS_SNAPSHOT_EXPR,
  evaluateUiMetrics,
};
