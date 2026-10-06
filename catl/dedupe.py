"""去重索引（``data/index/seen.json``）。

索引记录每一个**已经归档过**的 UID，是「回看窗口」机制能安全工作的另一半：
每晚查询最近 N 天的内容，再由索引剔除已归档项，于是漏跑的夜晚会被自动补回，
而重复运行又不会产生重复归档。

索引同时承担一个副职责：记录 ``pdf_ok=false`` 的条目，供下次运行重试 PDF 下载
（不重复写 Markdown，只补下 PDF）。
"""

import json
import logging
import os
import time
from datetime import date, timedelta

log = logging.getLogger(__name__)

INDEX_VERSION = 1


def empty_index():
    return {"version": INDEX_VERSION, "records": {}}


def load_index(path):
    """读取索引；文件损坏时改名留档并以空索引继续，绝不崩溃。

    重新归档是安全的：Markdown 是追加写、PDF 下载按文件名幂等。
    反之若在此处静默返回一个「看起来正常」的索引，会导致所有内容被误判为已归档。
    """
    if not path.exists():
        return empty_index()

    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or not isinstance(data.get("records"), dict):
            raise ValueError("结构不符合预期")
        data.setdefault("version", INDEX_VERSION)
        return data
    except Exception as exc:
        stamp = time.strftime("%Y%m%d%H%M%S")
        backup = path.with_name("%s.corrupt.%s.json" % (path.stem, stamp))
        try:
            os.replace(str(path), str(backup))
            log.warning("索引损坏（%s），已改名为 %s 并以空索引继续", exc, backup.name)
        except OSError as move_exc:
            log.warning("索引损坏且无法改名（%s），将以空索引继续", move_exc)
        return empty_index()


def save_index(path, index, retention_days=400):
    """原子写入，并裁剪掉过老的条目以免文件无限增长。"""
    cutoff = (date.today() - timedelta(days=int(retention_days))).isoformat()
    kept = {}
    for uid, entry in (index.get("records") or {}).items():
        first_seen = str(entry.get("first_seen") or "")
        if not first_seen or first_seen >= cutoff:
            kept[uid] = entry
    index["records"] = kept
    index["version"] = INDEX_VERSION
    index["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(index, fh, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(str(tmp), str(path))


def partition_new(records, index):
    """把抓到的记录切成 (新的, 已归档数)。"""
    known = index.get("records") or {}
    fresh, skipped = [], 0
    for record in records:
        if record.uid in known:
            skipped += 1
        else:
            fresh.append(record)
    return fresh, skipped


def mark_seen(index, record, today_iso):
    """把一个记录写入索引。

    除了去重本身，条目还承担两个用途：

    * ``pdf_url`` / ``pdate`` —— 供将来重试 PDF 下载；
    * 其余展示字段 —— 供 HTML 索引页渲染。这里刻意只存 PDF 的**文件名**
      而非绝对路径，索引页据此 + 子目录规则重建路径，项目移动后依然可用。
    """
    index.setdefault("records", {})[record.uid] = {
        "first_seen": today_iso,
        "cat": record.category,
        "title": record.title or "",
        "pdate": record.published_date,
        "publisher": record.publisher or "",
        "rating": record.rating or "",
        "url_html": record.url_html or "",
        "summary": (record.summary or "")[:200],
        "pdf_url": record.url_pdf,
        "pdf_name": os.path.basename(record.pdf_local_path)
                    if record.pdf_local_path else None,
        "pdf_size": record.pdf_size,
        "pdf_ok": record.pdf_ok,
    }


def set_pdf_ok(index, uid, ok, error=None):
    entry = (index.get("records") or {}).get(uid)
    if entry is None:
        return
    entry["pdf_ok"] = bool(ok)
    if ok:
        entry.pop("pdf_error", None)
    elif error:
        entry["pdf_error"] = str(error)[:200]


def retryable_pdf_entries(index):
    """索引里曾经下载失败、但仍有 PDF 直链的条目（供下次运行补下）。"""
    out = []
    for uid, entry in (index.get("records") or {}).items():
        if entry.get("pdf_url") and entry.get("pdf_ok") is False:
            out.append({
                "uid": uid,
                "cat": entry.get("cat") or "",
                "title": entry.get("title") or "",
                "pdate": entry.get("pdate") or "",
                "pdf_url": entry.get("pdf_url"),
            })
    return out
