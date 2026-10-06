"""生成可点击的 HTML 索引页。

Markdown 归档适合阅读和 diff，但本地 PDF 链接在不少编辑器里点不动。
这个索引页用浏览器打开，PDF 一键直达，并带按类别筛选与关键词搜索。

页面是**完全自包含**的（无外部 CSS/JS/字体），离线可用。
"""

import html
import json
import logging
import os
import time
from pathlib import Path

from . import pdf
from .models import (
    CATEGORY_ANNOUNCEMENT,
    CATEGORY_INDIVIDUAL,
    CATEGORY_INDUSTRY,
    CATEGORY_NEWS,
    CATEGORY_ORDER,
)

log = logging.getLogger(__name__)

CATEGORY_CLASS = {
    CATEGORY_INDIVIDUAL: "individual",
    CATEGORY_INDUSTRY: "industry",
    CATEGORY_ANNOUNCEMENT: "announcement",
    CATEGORY_NEWS: "news",
}


def _pdf_uri(entry, pdf_dir):
    """由索引里的 PDF 文件名重建绝对 file:// URI（找不到文件则返回 None）。"""
    name = entry.get("pdf_name")
    if not name:
        return None
    path = Path(pdf_dir) / pdf.pdf_subdir_name(entry.get("cat")) / name
    if not path.is_file():
        return None
    try:
        return path.as_uri()
    except ValueError:
        return None


def _size_label(num_bytes):
    if not num_bytes:
        return ""
    if num_bytes >= 1024 * 1024:
        return "%.1f MB" % (num_bytes / 1024.0 / 1024.0)
    return "%d KB" % max(1, round(num_bytes / 1024.0))


def _escape(value):
    return html.escape(str(value or ""), quote=True)


def _render_item(entry, pdf_dir):
    category = entry.get("cat") or ""
    css_class = CATEGORY_CLASS.get(category, "other")
    title = entry.get("title") or "(无标题)"
    url_html = entry.get("url_html") or ""

    if url_html:
        title_html = '<a class="title" href="%s" target="_blank" rel="noopener">%s</a>' % (
            _escape(url_html), _escape(title))
    else:
        title_html = '<span class="title">%s</span>' % _escape(title)

    meta_bits = []
    if entry.get("publisher"):
        meta_bits.append(_escape(entry["publisher"]))
    if entry.get("rating"):
        meta_bits.append("评级 " + _escape(entry["rating"]))
    if entry.get("pdate"):
        meta_bits.append(_escape(entry["pdate"]))
    if entry.get("summary"):
        meta_bits.append(_escape(entry["summary"])[:120])

    actions = []
    uri = _pdf_uri(entry, pdf_dir)
    if uri:
        size = _size_label(entry.get("pdf_size"))
        actions.append('<a class="pdf" href="%s">PDF%s</a>' % (
            _escape(uri), (" · " + size) if size else ""))
    elif entry.get("pdf_ok") is False:
        actions.append('<span class="pdf miss">PDF 下载失败</span>')

    search_blob = " ".join(filter(None, [
        title, entry.get("publisher"), entry.get("rating"),
        entry.get("pdate"), entry.get("summary")]))

    return (
        '<article class="item" data-cat="%s" data-text="%s">'
        '<div class="head"><span class="chip %s">%s</span>%s</div>'
        '<div class="meta">%s</div>'
        '<div class="actions">%s</div>'
        '</article>'
    ) % (
        _escape(category), _escape(search_blob.lower()), css_class,
        _escape(category), title_html,
        " · ".join(meta_bits) or "&nbsp;",
        "".join(actions),
    )


def _sort_key(entry):
    category = entry.get("cat") or ""
    try:
        order = CATEGORY_ORDER.index(category)
    except ValueError:
        order = len(CATEGORY_ORDER)
    # 发布日期倒序，同日按类别、标题
    return (entry.get("pdate") or "", -order, entry.get("title") or "")


def render(index, paths, generated_at=None):
    """渲染完整的 HTML 索引页。"""
    records = list((index.get("records") or {}).values())
    records.sort(key=_sort_key, reverse=True)

    counts = {}
    for entry in records:
        category = entry.get("cat") or "其他"
        counts[category] = counts.get(category, 0) + 1

    buttons = ['<button class="filter active" data-cat="">全部 <b>%d</b></button>'
               % len(records)]
    for category in CATEGORY_ORDER:
        if counts.get(category):
            buttons.append(
                '<button class="filter %s" data-cat="%s">%s <b>%d</b></button>'
                % (CATEGORY_CLASS.get(category, "other"), _escape(category),
                   _escape(category), counts[category]))

    summary = " · ".join("%s %d" % (c, counts[c]) for c in CATEGORY_ORDER if counts.get(c))
    if not records:
        summary = "暂无内容"

    items = "\n".join(_render_item(e, paths["pdf_dir"]) for e in records)
    if not records:
        items = '<p class="empty">归档为空。运行 <code>run_collect.py</code> 后会在此列出内容。</p>'

    stamp = generated_at or time.strftime("%Y-%m-%d %H:%M:%S")
    # 用 replace 而非 % 格式化：模板里含 CSS，任何字面量 % 都会让 % 格式化炸掉
    return (_TEMPLATE
            .replace("<!--SUMMARY-->", _escape(summary))
            .replace("<!--STAMP-->", _escape(stamp))
            .replace("<!--BUTTONS-->", "".join(buttons))
            .replace("<!--ITEMS-->", items))


def build(index, paths, cfg, generated_at=None):
    """生成并写入 HTML 索引页，返回写入的条目数。"""
    text = render(index, paths, generated_at)
    target = Path(paths["html_index"])
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(str(tmp), str(target))
    count = len(index.get("records") or {})
    log.info("已写入 HTML 索引页 %s（%d 条）", target, count)
    return count


_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>宁德时代 300750 · 研报归档</title>
<style>
:root{
  --bg:#f6f7f9; --card:#fff; --fg:#1f2328; --muted:#6b7280; --line:#e3e6ea;
  --individual:#2563eb; --industry:#0d9488; --announcement:#d97706; --news:#7c3aed;
}
@media (prefers-color-scheme: dark){
  :root{ --bg:#0d1117; --card:#161b22; --fg:#e6edf3; --muted:#8b949e; --line:#30363d;
         --individual:#6ea8fe; --industry:#3fd0c9; --announcement:#f0b429; --news:#b18cf5; }
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
  font:15px/1.6 -apple-system,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif}
.wrap{max-width:920px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:22px;margin:0 0 6px}
.sub{color:var(--muted);font-size:13px;margin:0 0 20px}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:18px;
  position:sticky;top:0;background:var(--bg);padding:12px 0;border-bottom:1px solid var(--line);z-index:5}
.filter{cursor:pointer;border:1px solid var(--line);background:var(--card);color:var(--fg);
  border-radius:999px;padding:5px 12px;font-size:13px;font-family:inherit}
.filter b{font-weight:600;opacity:.65;margin-left:2px}
.filter.active{border-color:currentColor;font-weight:600}
.filter.individual.active{color:var(--individual)}
.filter.industry.active{color:var(--industry)}
.filter.announcement.active{color:var(--announcement)}
.filter.news.active{color:var(--news)}
#q{flex:1;min-width:160px;padding:6px 12px;border-radius:999px;font-size:13px;
  border:1px solid var(--line);background:var(--card);color:var(--fg);font-family:inherit}
#q:focus{outline:2px solid var(--individual);outline-offset:-1px}
.item{background:var(--card);border:1px solid var(--line);border-radius:10px;
  padding:12px 14px;margin-bottom:10px}
.head{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.chip{font-size:11px;padding:2px 8px;border-radius:999px;white-space:nowrap;
  border:1px solid currentColor;opacity:.9}
.chip.individual{color:var(--individual)} .chip.industry{color:var(--industry)}
.chip.announcement{color:var(--announcement)} .chip.news{color:var(--news)}
.chip.other{color:var(--muted)}
.title{font-weight:600;text-decoration:none;color:inherit}
a.title:hover{text-decoration:underline}
.meta{color:var(--muted);font-size:12.5px;margin-top:4px;word-break:break-word}
.actions{margin-top:8px}
.pdf{display:inline-block;font-size:12.5px;text-decoration:none;
  border:1px solid var(--line);border-radius:6px;padding:3px 10px;color:var(--individual)}
.pdf:hover{background:var(--bg)}
.pdf.miss{color:var(--muted);border-style:dashed}
.empty{color:var(--muted);text-align:center;padding:48px 0}
code{background:var(--bg);padding:1px 5px;border-radius:4px;font-size:12.5px}
.hidden{display:none}
</style>
</head>
<body>
<div class="wrap">
  <h1>宁德时代 300750 · 研报归档</h1>
  <p class="sub"><!--SUMMARY--> &nbsp;|&nbsp; 生成时间 <!--STAMP--></p>
  <div class="bar">
    <!--BUTTONS-->
    <input id="q" type="search" placeholder="搜索标题 / 机构 / 摘要…">
  </div>
  <main id="list">
<!--ITEMS-->
  </main>
</div>
<script>
(function(){
  var list = document.getElementById('list');
  var items = Array.prototype.slice.call(list.querySelectorAll('.item'));
  var q = document.getElementById('q');
  var buttons = Array.prototype.slice.call(document.querySelectorAll('.filter'));
  var cat = '';
  function apply(){
    var term = q.value.trim().toLowerCase();
    items.forEach(function(el){
      var okCat = !cat || el.dataset.cat === cat;
      var okTerm = !term || (el.dataset.text || '').indexOf(term) !== -1;
      el.classList.toggle('hidden', !(okCat && okTerm));
    });
  }
  buttons.forEach(function(b){
    b.addEventListener('click', function(){
      buttons.forEach(function(x){ x.classList.remove('active'); });
      b.classList.add('active');
      cat = b.dataset.cat || '';
      apply();
    });
  });
  q.addEventListener('input', apply);
})();
</script>
</body>
</html>
"""
