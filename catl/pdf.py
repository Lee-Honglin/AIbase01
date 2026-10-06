"""PDF 下载：流式写入、魔数校验、原子落盘。

东方财富在出错时可能**用 200 返回一个 HTML 错误页**，因此不能只看状态码：
必须同时校验 Content-Type 含 ``pdf`` 且首字节是 ``%PDF``，否则会把一个假 PDF 存进归档。
"""

import logging
import os
import re
from pathlib import Path

from . import http
from .models import CATEGORY_ANNOUNCEMENT

log = logging.getLogger(__name__)

PDF_MAGIC = b"%PDF"
CHUNK_SIZE = 64 * 1024
ILLEGAL_FILENAME_RE = re.compile(r'[/\\:*?"<>|\x00-\x1f]')


def sanitize(name, max_length=80):
    """清掉文件名里的非法字符，并限制长度（中文按字符计，不做字节截断）。"""
    cleaned = ILLEGAL_FILENAME_RE.sub("_", str(name or "")).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip()
    return cleaned or "unnamed"


def report_pdf_name(record):
    """研报 PDF 文件名：``发布日期_infoCode_机构.pdf``。"""
    parts = [record.published_date, record.uid.split(":", 1)[-1], record.publisher]
    return sanitize("_".join(p for p in parts if p)) + ".pdf"


def announcement_pdf_name(record):
    """公告 PDF 文件名：``发布日期_art_code.pdf``。"""
    parts = [record.published_date, record.uid.split(":", 1)[-1]]
    return sanitize("_".join(p for p in parts if p)) + ".pdf"


def pdf_subdir_name(category):
    """PDF 存放的子目录名：研报走 reports，公告走 announcements。

    HTML 索引页靠它 + 文件名重建路径，因此索引里只需存文件名，
    不必存绝对路径 —— 项目移动后索引页依然有效。
    """
    return "announcements" if category == CATEGORY_ANNOUNCEMENT else "reports"


def local_pdf_path(record, pdf_dir):
    """PDF 的目标路径。

    文件名以**发布日期**打头（而非运行日期），这样补跑时内容会落到它自己那一天，
    且 ``(发布日期, uid)`` 组合天然保证了不会有重名冲突。
    """
    subdir = Path(pdf_dir) / pdf_subdir_name(record.category)
    name = (announcement_pdf_name(record)
            if record.category == CATEGORY_ANNOUNCEMENT
            else report_pdf_name(record))
    return subdir / name


def download(session, record, pdf_dir, hcfg, pcfg, referer=None):
    """下载一条记录的 PDF，回填 ``record.pdf_*`` 字段。返回是否成功。

    失败**不算致命错误**：记录照常归档，只是标注下载失败，留待下次运行重试。
    """
    if not record.url_pdf:
        record.pdf_ok = None
        return False

    dest = local_pdf_path(record, pdf_dir)
    min_bytes = int(pcfg.get("min_bytes", 1000))

    # 幂等：已存在且体积合理就不再请求
    if pcfg.get("skip_existing", True) and dest.exists() and dest.stat().st_size > min_bytes:
        record.pdf_local_path = str(dest)
        record.pdf_size = dest.stat().st_size
        record.pdf_ok = True
        return True

    headers = {"Referer": referer} if referer else None
    tmp = dest.with_name(dest.name + ".part")
    resp = None
    try:
        resp = http.open_stream(session, record.url_pdf, hcfg, headers=headers)
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if "pdf" not in content_type:
            raise ValueError("Content-Type 不是 PDF: %s" % (content_type or "(空)"))

        dest.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        first_chunk = True
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue
                if first_chunk:
                    if not chunk.startswith(PDF_MAGIC):
                        raise ValueError("首字节不是 %%PDF，疑似错误页")
                    first_chunk = False
                fh.write(chunk)
                total += len(chunk)
        if first_chunk:
            raise ValueError("响应为空")

        os.replace(str(tmp), str(dest))
        record.pdf_local_path = str(dest)
        record.pdf_size = total
        record.pdf_ok = True
        log.debug("PDF 已保存 %s (%d 字节)", dest.name, total)
        return True

    except Exception as exc:
        record.pdf_ok = False
        record.pdf_error = str(exc)
        log.warning("PDF 下载失败 %s: %s", record.url_pdf, exc)
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return False

    finally:
        if resp is not None:
            resp.close()
