#!/usr/bin/env python3
"""构建向量 + BM25 双索引。

输出到 data/index/：
  chunks.jsonl          全部 chunk（带 doc_id）
  bm25.pkl              BM25 倒排索引
  vectors.npy           窗口向量（L2 归一化，float32）
  vector_doc_ids.npy    每个向量窗口对应的 doc_id
  vector_shape.npy      [doc 数, 向量维度, 窗口数]
  index_info.json       构建记录

用法：
    python -I scripts/build_index.py
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from engine.bm25 import BM25Index  # noqa: E402
from engine.vector import MODEL_NAME, embed_texts, make_windows  # noqa: E402


def main():
    config.INDEX_DIR.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((config.PDF_DIR / "reports_manifest.json").read_text(encoding="utf-8"))

    chunks = []
    for company in config.COMPANIES:
        code = company["code"]
        path = config.EXTRACTED_DIR / f"{code}.jsonl"
        rows = [json.loads(line) for line in open(path, encoding="utf-8")]
        for row in rows:
            row["doc_id"] = len(chunks)
            row["short_name"] = company["short"]
            chunks.append(row)

    # 统一 meta 里的公司短名，并填上公告日期
    for ch in chunks:
        ch.setdefault("company", ch["short_name"])
        m = manifest.get(ch["code"], {})
        ch["announcement_date"] = m.get("announcement_date", "")

    print(f"载入 {len(chunks)} 个 chunks")

    # 1) 保存 chunks
    with open(config.INDEX_DIR / "chunks.jsonl", "w", encoding="utf-8") as fh:
        for ch in chunks:
            fh.write(json.dumps(ch, ensure_ascii=False) + "\n")

    # 2) BM25
    t0 = time.time()
    bm25 = BM25Index()
    bm25.build(chunks)
    bm25.save(config.INDEX_DIR / "bm25.pkl")
    print(f"BM25 构建完成：{len(bm25.postings)} 个词项，{time.time() - t0:.1f}s")

    # 3) 向量
    t0 = time.time()
    windows, doc_ids = [], []
    for ch in chunks:
        for w in make_windows(ch):
            windows.append(w)
            doc_ids.append(ch["doc_id"])
    print(f"生成 {len(windows)} 个向量窗口，平均 {len(windows) / len(chunks):.2f} 窗/块")
    vectors = embed_texts(windows, config.DATA_DIR / "models", batch_size=64, show_progress=False)
    np.save(config.INDEX_DIR / "vectors.npy", vectors)
    np.save(config.INDEX_DIR / "vector_doc_ids.npy", np.asarray(doc_ids, dtype=np.int32))
    np.save(
        config.INDEX_DIR / "vector_shape.npy",
        np.asarray([len(chunks), vectors.shape[1], vectors.shape[0]], dtype=np.int32),
    )
    print(f"向量构建完成：shape={vectors.shape}，{time.time() - t0:.1f}s")

    info = {
        "num_chunks": len(chunks),
        "num_windows": int(vectors.shape[0]),
        "vector_dim": int(vectors.shape[1]),
        "embedding_model": MODEL_NAME,
        "companies": [c["short"] for c in config.COMPANIES],
        "num_companies": len(config.COMPANIES),
        "report_year": config.REPORT_YEAR,
        "bm25_terms": len(bm25.postings),
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (config.INDEX_DIR / "index_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(info, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
