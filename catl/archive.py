"""Markdown 归档的渲染与写入（每次运行产出当期一份）。"""

import logging
import os
import urllib.parse
from pathlib import Path

from .models import CATEGORY_NEWS, CATEGORY_ORDER

log = logging.getLogger(__name__)


def daily_path(markdown_dir, day):
    """``data/markdown/YYYY/MM/YYYY-MM-DD.md``，以**运行日期**命名。"""
    return Path(markdown_dir) / ("%04d" % day.year) / ("%02d" % day.month) / (
        "%s.md" % day.isoformat())


def _num(value):
    """把 ``30.9380000000`` 这类数值字符串格式化成 ``30.94``。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number == int(number):
        return str(int(number))
    return ("%.2f" % number).rstrip("0").rstrip(".")


def _size(num_bytes):
    if not num_bytes:
        return ""
    if num_bytes >= 1024 * 1024:
        return "%.1f MB" % (num_bytes / 1024.0 / 1024.0)
    return "%d KB" % max(1, round(num_bytes / 1024.0))


def _blank(value):
    """空值判定：空串、None、纯空白都算空（上游字段经常是 ""）。"""
    if value is None:
        return True
    return not str(value).strip()


def _pdf_link(record, md_file, pdf_dir, style="file"):
    """生成指向 PDF 的链接。

    两种风格，由 ``config.json`` 的 ``archive.pdf_link_style`` 决定：

    * ``file``（默认）—— 绝对 ``file://`` URI。点击即在系统默认应用里打开，
      不受归档文件自身位置影响；代价是链接绑定本机绝对路径，项目一旦移动就失效。
    * ``relative`` —— 相对路径。可随归档一起搬迁/同步，但要求打开它的程序
      支持解析相对链接。

    两种都必须做**百分号编码**：PDF 文件名含中文（机构名），而 Markdown 链接目标
    是一个 URI，非 ASCII 字符不编码的话渲染器无法解析，点了没反应。
    ``Path.as_uri()`` 会自动完成编码。
    """
    if not record.pdf_local_path:
        return None
    path = Path(record.pdf_local_path)
    if style == "relative":
        md_dir = Path(md_file).parent
        rel = os.path.relpath(str(path), str(md_dir))
        return urllib.parse.quote(rel.replace(os.sep, "/"))
    try:
        return path.as_uri()
    except ValueError:                      # 非绝对路径时退回相对链接
        md_dir = Path(md_file).parent
        rel = os.path.relpath(str(path), str(md_dir))
        return urllib.parse.quote(rel.replace(os.sep, "/"))


def _render_record(record, index, md_file, pdf_dir, pdf_link_style="file"):
    lines = []

    title = record.title or "(无标题)"
    if record.url_html:
        lines.append("### %d. [%s](%s)" % (index, title, record.url_html))
    else:
        lines.append("### %d. %s" % (index, title))

    # 机构 / 评级 / 作者（研报）
    meta_bits = []
    if not _blank(record.publisher):
        meta_bits.append("机构: %s" % record.publisher)
    if not _blank(record.rating):
        rating = record.rating
        previous = (record.extra or {}).get("lastEmRatingName")
        if not _blank(previous) and previous != rating:
            rating = "%s（上次 %s）" % (rating, previous)
        meta_bits.append("评级: %s" % rating)
    if record.authors:
        meta_bits.append("作者: %s" % ", ".join(record.authors))
    if meta_bits:
        lines.append("- " + " | ".join(meta_bits))

    # 发布 / 行业 / 公告类别
    second_bits = []
    if not _blank(record.published_date):
        second_bits.append("发布: %s" % record.published_date)
    if not _blank(record.industry):
        second_bits.append("行业: %s" % record.industry)
    columns = (record.extra or {}).get("columns")
    if columns:
        second_bits.append("类别: %s" % ", ".join(columns))
    if second_bits:
        lines.append("- " + " | ".join(second_bits))

    # 目标价 / EPS / PE
    extra = record.extra or {}
    valuation = []
    aim_high = extra.get("indvAimPriceT")
    aim_low = extra.get("indvAimPriceL")
    if not _blank(aim_high) or not _blank(aim_low):
        if not _blank(aim_high) and not _blank(aim_low) and aim_high != aim_low:
            valuation.append("目标价: %s–%s" % (_num(aim_low), _num(aim_high)))
        else:
            valuation.append("目标价: %s" % _num(aim_high or aim_low))
    for label, key in (("今年EPS", "predictThisYearEps"),
                       ("明年EPS", "predictNextYearEps"),
                       ("明年PE", "predictNextYearPe")):
        if not _blank(extra.get(key)):
            valuation.append("%s: %s" % (label, _num(extra[key])))
    if valuation:
        lines.append("- " + " | ".join(valuation))

    # 新闻：媒体 + 时间 + 摘要
    if record.category == CATEGORY_NEWS:
        news_bits = []
        if not _blank(record.publisher):
            news_bits.append("媒体: %s" % record.publisher)
        if not _blank(record.published_at):
            news_bits.append(record.published_at[:16])
        if news_bits:
            lines.append("- " + " | ".join(news_bits))
        if not _blank(record.summary):
            lines.append("- 摘要: %s" % record.summary.replace("\n", " "))

    # PDF
    if record.url_pdf:
        rel = _pdf_link(record, md_file, pdf_dir, pdf_link_style)
        if rel:
            size = _size(record.pdf_size)
            suffix = " (%s)" % size if size else ""
            # 链接文字用未编码的文件名，保持可读
            display = os.path.basename(record.pdf_local_path)
            lines.append("- PDF: [%s](%s)%s" % (display, rel, suffix))
        elif record.pdf_ok is False:
            reason = record.pdf_error or "未知原因"
            lines.append("- PDF: 下载失败（%s）" % reason)
        else:
            lines.append("- PDF: [原文](%s)" % record.url_pdf)

    return "\n".join(lines)


def render_daily(day, records, meta, markdown_dir, pdf_dir, appendix=False,
                 pdf_link_style="file"):
    """渲染当天的归档文件内容。"""
    md_file = daily_path(markdown_dir, day)

    header = []
    title = "# %s %s 归档 — %s" % (
        meta.get("display_name", ""), meta.get("ticker", ""), day.isoformat())
    if appendix:
        title += "（追加运行）"
    header.append(title)
    header.append("")

    header.append("- 运行时间: %s (%s)" % (meta.get("run_at", ""), meta.get("tz", "Asia/Shanghai")))
    header.append("- 采集窗口: %s（回看以抗漏跑）" % meta.get("windows_text", ""))
    header.append("- 新增: %s" % meta.get("counts_text", ""))
    header.append("- 来源状态: %s" % meta.get("sources_text", ""))
    header.append("- PDF: %s" % meta.get("pdf_text", ""))

    body = []
    by_category = {}
    for record in records:
        by_category.setdefault(record.category, []).append(record)

    for category in CATEGORY_ORDER:
        items = by_category.get(category) or []
        if not items:
            continue
        # 新发布的排前面
        items.sort(key=lambda r: (r.published_at or "", r.title or ""), reverse=True)
        body.append("## %s (%d)" % (category, len(items)))
        body.append("")
        for index, record in enumerate(items, 1):
            body.append(_render_record(record, index, md_file, pdf_dir, pdf_link_style))
            body.append("")

    detail = ["## 运行细节"]
    new_uids = meta.get("new_uids") or []
    if new_uids:
        # 全量铺开会让归档文件难以阅读，超过 15 条就折叠
        if len(new_uids) > 15:
            detail.append("- 新增 UID: %s … （共 %d 条）"
                          % (", ".join(new_uids[:15]), len(new_uids)))
        else:
            detail.append("- 新增 UID: %s" % ", ".join(new_uids))
    detail.append("- 跳过（已在库）: %d" % int(meta.get("skipped", 0)))
    failures = meta.get("failures") or []
    if failures:
        detail.append("- 失败:")
        for item in failures:
            detail.append("  - %s" % item)
    else:
        detail.append("- 失败: 无")
    retries = meta.get("pdf_retries") or []
    if retries:
        detail.append("- PDF 补偿重试: %s" % ", ".join(retries))

    return "\n".join(header) + "\n\n" + "\n".join(body) + "\n" + "\n".join(detail) + "\n"


def write_daily_file(path, text):
    """写入归档文件；若当天文件已存在则**追加**，绝不覆盖已归档内容。

    返回 True 表示这是一次追加。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    with open(path, "a" if existed else "w", encoding="utf-8", newline="\n") as fh:
        if existed:
            fh.write("\n\n---\n\n")
        fh.write(text)
    return existed
