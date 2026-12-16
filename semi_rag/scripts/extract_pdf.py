#!/usr/bin/env python3
"""从年报 PDF 提取文字与表格，切块并带上公司、章节、页码元数据。

- 文字：PyMuPDF 按阅读顺序抽取文本块；自动剔除跨页重复的页眉/页码页脚。
- 表格：PyMuPDF find_tables 识别，按行列还原为 Markdown 表格；文字块若落在表格
  区域内则不重复输出。超长表格按行切分并重复表头。
- 切块：每块约 700~1000 字（表格可更长），元数据包含 company/code/chapter/section/page。
  输出 data/extracted/{code}.jsonl，每行一个 chunk；另写 stats。

用法：
    python -I scripts/extract_pdf.py
"""
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import fitz  # PyMuPDF

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

CHAPTER_RE = re.compile(r"^第[一二三四五六七八九十百零〇]+节\s*\S+")
CHAPTER_ONLY_RE = re.compile(r"^第[一二三四五六七八九十百零〇]+节\s*$")
SECTION_RE = re.compile(r"^(?:[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）)\s*\S+")
TOC_DOTS_RE = re.compile(r"\.{3,}|…{2,}")
PAGE_FOOTER_RE = re.compile(r"^\s*(?:\d+\s*/\s*\d+|第?\s*\d+\s*页(?:\s*/\s*共?\s*\d+\s*页)?)\s*$")
SENT_SPLIT_RE = re.compile(r"(?<=[。；！？])")

TARGET_CHARS = 750
MAX_CHARS = 1050
MIN_FLUSH = 150
MAX_TABLE_CHARS = 1400


def _norm_line(s):
    return re.sub(r"\s+", " ", s or "").strip()


def detect_repeated_lines(doc):
    """统计跨页高频短行（页眉、页脚）。"""
    freq = Counter()
    n = len(doc)
    for page in doc:
        seen = set()
        for line in page.get_text("text").splitlines():
            line = _norm_line(line)
            if not line or len(line) > 80:
                continue
            seen.add(line)
        freq.update(seen)
    threshold = max(8, int(n * 0.25))
    return {line for line, c in freq.items() if c >= threshold}


def _is_noise_line(line, repeated):
    if not line:
        return True
    if line in repeated:
        return True
    if PAGE_FOOTER_RE.match(line):
        return True
    return False


def _clean_cell(cell):
    if cell is None:
        return ""
    s = str(cell).replace("\r", " ").replace("\n", " ")
    s = s.replace("|", "｜")
    return re.sub(r"\s+", " ", s).strip()


def table_to_markdown(rows):
    """把二维单元格数组转成标准 Markdown 表格（第一行为表头）。"""
    cleaned = []
    for row in rows or []:
        cells = [_clean_cell(c) for c in row]
        if any(cells):
            cleaned.append(cells)
    if len(cleaned) < 2:
        return ""
    ncols = max(len(r) for r in cleaned)
    if ncols < 2:
        return ""
    cleaned = [r + [""] * (ncols - len(r)) for r in cleaned]
    header, body = cleaned[0], cleaned[1:]
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * ncols) + " |"]
    for r in body:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def table_rows_to_chunks(rows, header_context, max_chars=MAX_TABLE_CHARS):
    """超长表格按行拆分为多个 Markdown 片段，每段重复表头。"""
    cleaned = []
    for row in rows or []:
        cells = [_clean_cell(c) for c in row]
        if any(cells):
            cleaned.append(cells)
    if len(cleaned) < 2:
        return []
    ncols = max(len(r) for r in cleaned)
    if ncols < 2:
        return []
    cleaned = [r + [""] * (ncols - len(r)) for r in cleaned]
    header, body = cleaned[0], cleaned[1:]
    header_md = "| " + " | ".join(header) + " |\n| " + " | ".join(["---"] * ncols) + " |"
    chunks = []
    buf = []
    size = len(header_md)
    for i, row in enumerate(body):
        row_md = "| " + " | ".join(row) + " |"
        if buf and size + len(row_md) + 1 > max_chars:
            title = header_context or "表格"
            suffix = f"（续 {len(chunks) + 1}）" if chunks else ""
            chunks.append(f"{title}{suffix}\n{header_md}\n" + "\n".join(buf))
            buf, size = [], len(header_md)
        buf.append(row_md)
        size += len(row_md) + 1
    if buf:
        title = header_context or "表格"
        suffix = f"（续 {len(chunks) + 1}）" if chunks else ""
        chunks.append(f"{title}{suffix}\n{header_md}\n" + "\n".join(buf))
    return chunks


def split_long_text(text, max_chars=MAX_CHARS):
    """按句号/分号拆分超长段落。"""
    if len(text) <= max_chars:
        return [text]
    parts, buf = [], ""
    for sent in SENT_SPLIT_RE.split(text):
        if not sent:
            continue
        if buf and len(buf) + len(sent) > max_chars:
            parts.append(buf.strip())
            # 保留少量重叠，避免跨块语义断裂
            tail = buf[-80:]
            buf = tail + sent
        else:
            buf += sent
    if buf.strip():
        parts.append(buf.strip())
    return parts


def _overlap_ratio(block_bbox, table_bboxes):
    bx0, by0, bx1, by1 = block_bbox
    area = max(1.0, (bx1 - bx0) * (by1 - by0))
    best = 0.0
    for tx0, ty0, tx1, ty1 in table_bboxes:
        ix = max(0.0, min(bx1, tx1) - max(bx0, tx0))
        iy = max(0.0, min(by1, ty1) - max(by0, ty0))
        best = max(best, (ix * iy) / area)
    return best


def _line_kind(line, cur_chapter, cur_section):
    """返回更新后的 (chapter, section, is_heading)。"""
    clean = line.strip()
    if TOC_DOTS_RE.search(clean):
        return cur_chapter, cur_section, False
    if len(clean) <= 45 and CHAPTER_RE.match(clean) and "。" not in clean:
        return clean, "", True
    if len(clean) <= 60 and SECTION_RE.match(clean) and "。" not in clean:
        return cur_chapter, clean, True
    return cur_chapter, cur_section, False


def extract_pdf(pdf_path, meta):
    doc = fitz.open(pdf_path)
    repeated = detect_repeated_lines(doc)
    company = meta.get("short") or meta["name"]
    meta = dict(meta, short=company)
    code = meta["code"]
    report_year = meta["report_year"]
    chunks = []
    chapter = ""
    section = ""
    stats = {"pages": len(doc), "tables": 0, "text_chunks": 0, "table_chunks": 0, "empty_pages": 0}

    for pno in range(len(doc)):
        page = doc[pno]
        page_num = pno + 1

        # 1) 表格识别
        table_items = []
        table_bboxes = []
        try:
            found = page.find_tables()
            raw_tables = list(found.tables)
        except Exception:  # noqa: BLE001
            raw_tables = []
        for tbl in raw_tables:
            bbox = tuple(tbl.bbox)
            table_bboxes.append(bbox)
            rows = tbl.extract()
            # 过滤掉只有单行/单列或内容极少的伪表格
            nonempty = sum(1 for r in rows if any((c or "").strip() for c in r))
            max_cols = max((len(r) for r in rows), default=0)
            if nonempty < 2 or max_cols < 2:
                continue
            table_items.append({"kind": "table", "bbox": bbox, "rows": rows})

        # 2) 文本块
        blocks = page.get_text("blocks", sort=True)
        text_items = []
        for b in blocks:
            x0, y0, x1, y1, text, *_ = b
            if _overlap_ratio((x0, y0, x1, y1), table_bboxes) > 0.35:
                continue
            raw_lines = [_norm_line(l) for l in text.splitlines()]
            lines = [l for l in raw_lines if l and not _is_noise_line(l, repeated)]
            if not lines:
                continue
            text_items.append({"kind": "text", "bbox": (x0, y0, x1, y1), "lines": lines})

        items = sorted(table_items + text_items, key=lambda it: (round(it["bbox"][1], 1), it["bbox"][0]))
        if not items:
            stats["empty_pages"] += 1
            continue

        seq = 0
        page_text_parts = []
        page_text_sections = []
        pending_chapter = None

        def flush_text():
            nonlocal seq, page_text_parts, page_text_sections, pending_chapter
            if pending_chapter:
                chapter_token = pending_chapter
                pending_chapter = None
                page_text_parts.append(chapter_token)
                page_text_sections.append((chapter_token, ""))
            if not page_text_parts:
                return
            body = "\n".join(page_text_parts).strip()
            page_text_parts = []
            if len(body) < 15:
                page_text_sections = []
                return
            ch = page_text_sections[0][0] if page_text_sections else chapter
            sec = page_text_sections[0][1] if page_text_sections else section
            for piece in split_long_text(body, MAX_CHARS):
                if len(piece.strip()) < 15:
                    continue
                seq += 1
                chunks.append(make_chunk(meta, ch, sec, page_num, seq, "text", piece))
                stats["text_chunks"] += 1
            page_text_sections = []

        # 记录当前块所属章节（块内可能包含小标题）
        for idx_item, it in enumerate(items):
            if it["kind"] == "table":
                flush_text()
                stats["tables"] += 1
                # 表格上下文：取表格上方最近文本的前 60 字
                ctx = ""
                for prev in reversed(items[:idx_item]):
                    if prev["kind"] == "text" and prev["bbox"][1] < it["bbox"][1]:
                        ctx = _norm_line(" ".join(prev["lines"]))[:60]
                        break
                if not ctx and section:
                    ctx = section
                title = f"表格：{ctx}" if ctx else "表格"
                for piece in table_rows_to_chunks(it["rows"], title):
                    seq += 1
                    chunks.append(make_chunk(meta, chapter, section, page_num, seq, "table", piece))
                    stats["table_chunks"] += 1
                continue

            # 文本块：逐行更新章节，并累积
            for line in it["lines"]:
                if pending_chapter:
                    is_title = (
                        len(line) <= 32
                        and "。" not in line
                        and "，" not in line
                        and not TOC_DOTS_RE.search(line)
                        and not CHAPTER_RE.match(line)
                        and not CHAPTER_ONLY_RE.match(line)
                        and not SECTION_RE.match(line)
                    )
                    if is_title:
                        chapter = f"{pending_chapter} {line}"
                        section = ""
                        pending_chapter = None
                        page_text_parts.append(f"{chapter}")
                        page_text_sections.append((chapter, section))
                        continue
                    chapter = pending_chapter
                    section = ""
                    pending_chapter = None
                if CHAPTER_ONLY_RE.match(line):
                    if page_text_parts and sum(len(x) for x in page_text_parts) >= MIN_FLUSH:
                        flush_text()
                    # 先清掉旧块，避免章节标题被标成上一章
                    if page_text_parts:
                        flush_text()
                    pending_chapter = line.strip()
                    continue
                chapter, section, is_heading = _line_kind(line, chapter, section)
                if is_heading and page_text_parts and sum(len(x) for x in page_text_parts) >= MIN_FLUSH:
                    flush_text()
                page_text_parts.append(line)
                page_text_sections.append((chapter, section))
                if sum(len(x) for x in page_text_parts) > TARGET_CHARS * 2:
                    flush_text()
        flush_text()

    return chunks, stats


def make_chunk(meta, chapter, section, page_num, seq, kind, body):
    header = (
        f"公司：{meta['short']}（{meta['code']}，{meta['segment']}）｜"
        f"报告：{meta['report_year']}年年度报告｜"
        f"章节：{chapter or '未分类'}{' / ' + section if section else ''}｜"
        f"页码：第{page_num}页"
    )
    chunk_id = f"{meta['code']}_{page_num:04d}_{seq:02d}_{kind}"
    return {
        "chunk_id": chunk_id,
        "company": meta["short"],
        "code": meta["code"],
        "segment": meta["segment"],
        "report_year": meta["report_year"],
        "report_title": meta["title"],
        "pdf_file": meta["file"],
        "source_url": meta["url"],
        "chapter": chapter or "未分类",
        "section": section,
        "page": page_num,
        "type": kind,
        "header": header,
        "content": body,
        "text": header + "\n" + body,
    }


def main():
    manifest_path = config.PDF_DIR / "reports_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    config.EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
    all_stats = {}
    t0 = time.time()
    total_chunks = 0

    for company in config.COMPANIES:
        code = company["code"]
        meta = manifest[code]
        pdf_path = config.PDF_DIR / meta["file"]
        t = time.time()
        chunks, stats = extract_pdf(pdf_path, meta)
        out_path = config.EXTRACTED_DIR / f"{code}.jsonl"
        with open(out_path, "w", encoding="utf-8") as fh:
            for c in chunks:
                fh.write(json.dumps(c, ensure_ascii=False) + "\n")
        stats["chunks"] = len(chunks)
        stats["chars"] = sum(len(c["content"]) for c in chunks)
        stats["seconds"] = round(time.time() - t, 1)
        all_stats[code] = stats
        total_chunks += len(chunks)
        print(
            f"{code} {company['short']:6s} pages={stats['pages']:3d} tables={stats['tables']:3d} "
            f"chunks={stats['chunks']:4d} (text={stats['text_chunks']}, table={stats['table_chunks']}) "
            f"{stats['seconds']}s"
        )

    (config.EXTRACTED_DIR / "extraction_stats.json").write_text(
        json.dumps(all_stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n合计 {total_chunks} 个块，耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
