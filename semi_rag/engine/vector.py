"""向量索引：BGE 中文小模型 + 分窗 max-pool。"""
import os
import re
import warnings
from pathlib import Path

import numpy as np

# 国内网络环境默认走镜像；如可直连 HuggingFace 可自行覆盖该环境变量
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

MODEL_NAME = "BAAI/bge-small-zh-v1.5"
MAX_WINDOW_CHARS = 440
OVERLAP_CHARS = 50


def make_windows(chunk, max_chars=MAX_WINDOW_CHARS):
    """把 chunk 切成不超过 max_chars 的若干窗口；表格每个窗口都重复表头。"""
    header = chunk["header"]
    content = chunk["content"]
    max_body = max(120, max_chars - len(header) - 1)

    if chunk["type"] == "table":
        lines = content.split("\n")
        # 形如: 标题 / | 表头 | / | --- | / 数据行...
        if len(lines) >= 3 and lines[1].startswith("|") and lines[2].startswith("|"):
            prefix = header + "\n" + "\n".join(lines[:3])
            rows = lines[3:]
        else:
            prefix = header
            rows = lines
        max_rows_chars = max(80, max_chars - len(prefix) - 1)
        windows, buf = [], []
        size = 0
        for row in rows:
            if buf and size + len(row) + 1 > max_rows_chars:
                windows.append(prefix + "\n" + "\n".join(buf))
                buf, size = [], 0
            buf.append(row[: max_rows_chars])
            size += len(row) + 1
        if buf:
            windows.append(prefix + "\n" + "\n".join(buf))
        return windows or [header + "\n" + content[:max_body]]

    segs = re.split(r"(?<=[。；！？\n])", content)
    windows, buf = [], ""
    for seg in segs:
        if not seg:
            continue
        if buf and len(buf) + len(seg) > max_body:
            windows.append(header + "\n" + buf.strip())
            buf = buf[-OVERLAP_CHARS:] + seg if len(buf) > OVERLAP_CHARS else seg
        else:
            buf += seg
    if buf.strip():
        windows.append(header + "\n" + buf.strip())
    return windows or [header + "\n" + content[:max_body]]


def embed_texts(texts, cache_dir, batch_size=64, show_progress=False):
    from fastembed import TextEmbedding

    model = TextEmbedding(model_name=MODEL_NAME, cache_dir=str(cache_dir))
    vecs = list(model.embed(texts, batch_size=batch_size, show_progress_bar=show_progress))
    arr = np.asarray(vecs, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


class VectorIndex:
    def __init__(self, vectors, doc_ids, n_docs, cache_dir):
        self.vectors = vectors
        self.doc_ids = doc_ids
        self.n_docs = n_docs
        self.cache_dir = str(cache_dir)
        self._model = None

    @classmethod
    def load(cls, index_dir, cache_dir):
        vectors = np.load(Path(index_dir) / "vectors.npy")
        doc_ids = np.load(Path(index_dir) / "vector_doc_ids.npy")
        info = np.load(Path(index_dir) / "vector_shape.npy")
        return cls(vectors, doc_ids, int(info[0]), cache_dir)

    def _get_model(self):
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(model_name=MODEL_NAME, cache_dir=self.cache_dir)
        return self._model

    def embed_query(self, query):
        vec = next(iter(self._get_model().embed([query], batch_size=1)))
        vec = np.asarray(vec, dtype=np.float32)
        n = np.linalg.norm(vec)
        return vec / n if n else vec

    def search(self, query, top_k=50, allowed_mask=None):
        """返回 [(doc_id, score)]，先做窗口 max-pool，再按文档分排序。"""
        qv = self.embed_query(query)
        with warnings.catch_warnings():
            # macOS Accelerate 对部分 float32 点积会报无害的 divide-by-zero 警告
            warnings.simplefilter("ignore", RuntimeWarning)
            raw = self.vectors @ qv  # 每行一个窗口
        doc_scores = np.full(self.n_docs, -1e9, dtype=np.float32)
        np.maximum.at(doc_scores, self.doc_ids, raw)
        if allowed_mask is not None:
            doc_scores = np.where(allowed_mask, doc_scores, -1e9)
        top_k = min(top_k, self.n_docs)
        if top_k >= self.n_docs:
            order = np.argsort(-doc_scores)
        else:
            cand = np.argpartition(-doc_scores, top_k - 1)[:top_k]
            order = cand[np.argsort(-doc_scores[cand])]
        return [(int(i), float(doc_scores[i])) for i in order if doc_scores[i] > -1e8]
