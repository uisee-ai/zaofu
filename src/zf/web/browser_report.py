"""Script-free, self-contained export of a verified board receipt."""

from html import escape

from zf.web.browser_runner import JOURNEY, PERSIST


def render_report(run: dict, *, before: dict | None = None, summary: dict | None = None) -> str:
    def text(value):
        return escape(str(value), quote=True)

    title = "工单创建、编辑与持久化" if run["binding"]["scenario"] == PERSIST else "工单筛选与清除"
    if run["binding"]["scenario"] == JOURNEY:
        title = "本地静态页面验证"
    parts = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src data:">
<title>ZaoFu · """ + title + """</title>
<style>
body{margin:4vw auto;padding:0 4vw;max-width:1080px;background:#f5f6f9;color:#182735;font:16px/1.65 system-ui;overflow-wrap:anywhere}
h2{margin-top:48px}b{color:#116758}section,figure{margin:16px 0;border-radius:14px;background:white;padding:18px}
img,video{display:block;max-width:100%;margin:12px auto}small{color:#536575}code{font-size:13px}
</style><body><b>ZaoFu　 /　 Browser</b><h1>""" + title + """</h1>""",
    ]
    if before and summary:
        parts.append("<h2>修复交付 · 等待人工验收</h2><section>")
        for label, value in summary.items():
            parts.append(f"<strong>{text(label)}</strong><pre style='white-space:pre-wrap'>{text(value)}</pre>")
        parts.append("</section><h2>01　复现</h2>")
        parts.append(_evidence(before))
        parts.append("<h2>02　修复后回归</h2>")
    return "".join(parts) + _evidence(run) + "</body></html>"


def _evidence(run: dict) -> str:
    def text(value):
        return escape(str(value), quote=True)

    binding = run["binding"]
    parts = [
        f"<section>{text(run['backend'])} · {text(run['status'])}",
        " · 当前工作树已改变" if run.get("stale") else "",
        f"<br>{text(run['created'])} → {text(run.get('finished', '—'))}",
        f"<p>{text(run.get('reason', ''))}</p>",
        ("<p>仅加载已确认的本地静态文件。逐步执行后验证可见文本。</p>" if binding["scenario"] == JOURNEY else
         "<p>创建 → 刷新 → 标为已完成 → 再次刷新。预期保留同一张工单，仅状态发生变化。</p>"
         if binding["scenario"] == PERSIST else
         "<p>林 / 待处理　王 / 处理中　·　预期 2 → 1 → 2 → 2，清除后两个条件为空，刷新后数据不变。</p>"),
    ]
    for field in (
        "project",
        "parent",
        "id",
        "digest",
        "node",
        "checkout_id",
        "scenario",
        "head",
        "tree",
        "source",
        "policy",
    ):
        parts.append(
            f"<small>{field}　<code>{text(run.get(field, binding.get(field, '—')))}</code></small><br>"
        )
    parts.append("</section><h2>MCP · zfboard/board_step</h2>")
    parts.append(
        "　→　".join(f"{text(c['op'])} ({text(c['items'])})" for c in run.get("calls", [])) or "无已确认调用"
    )
    for i, attempt in enumerate(run.get("attempts", []), 1):
        parts.append(f"<h2>{i:02}　{text(attempt['mode'])} · {text(attempt['engine'])}</h2>")
        parts.append(
            f"<b>{text(attempt['status'])}</b>　{text(attempt['duration_ms'])} ms　{text(attempt.get('reason', ''))}"
        )
        parts.append(
            "<p><small>"
            + " · ".join(text(attempt[k]) for k in ("version", "chrome", "image") if attempt.get(k))
            + "</small></p>"
        )
        for step in attempt.get("steps", []):
            ticket = (f"工单状态 {text(step['ticket_status'])} · 编号摘要 {text(step['ticket_id_hash'][:12])} · "
                      if step.get("ticket_id_hash") else "")
            details = (text(step["action"]) if binding["scenario"] == JOURNEY else
                       f"{text(step['items'])} 条 · {text(step['owner'] or '全部负责人')} · {text(step['status'] or '全部状态')}")
            parts.append(
                f"<figure>{ticket}<strong>{text(step['op'])}</strong> · {details} · "
                f"{'通过' if step['ok'] else '失败'} · {text(step.get('elapsed_ms', 0))} ms"
                f'<img alt="验证截图" src="data:image/png;base64,{text(step["png"])}">'
                f"<small>数据 SHA-256　{text(step['dataHash'])}</small></figure>"
            )
            if step.get("video"):
                parts.append(
                    f'<video controls preload="metadata" src="data:video/webm;base64,{text(step["video"])}"></video>'
                )
            if step.get("mediaError"):
                parts.append("<p>录屏不可用</p>")
    return "".join(parts)
