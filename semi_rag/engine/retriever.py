"""混合检索：BM25 + 向量（RRF 融合），支持公司过滤与跨公司全景检索。"""
import json
from collections import OrderedDict

import numpy as np

from .bm25 import BM25Index
from .vector import VectorIndex

ALIASES = {
    "688981": ["中芯国际", "中芯", "688981", "SMIC"],
    "688347": ["华虹公司", "华虹半导体", "华虹", "688347"],
    "002371": ["北方华创", "北方华创科技", "002371"],
    "688012": ["中微公司", "中微半导体", "中微", "688012"],
    "688072": ["拓荆科技", "拓荆", "688072"],
    "603501": ["韦尔股份", "豪威集团", "韦尔", "豪威", "603501"],
    "603986": ["兆易创新", "兆易", "603986"],
    "688008": ["澜起科技", "澜起", "688008"],
    "002049": ["紫光国微", "002049"],
    "600584": ["长电科技", "长电", "600584"],
    "688126": ["沪硅产业", "沪硅", "688126"],
    "300661": ["圣邦股份", "圣邦", "300661"],
}

PANORAMA_KEYWORDS = [
    "各公司", "各家企业", "各家", "所有公司", "全部公司", "12家", "十二家",
    "哪家公司", "哪几家公司", "哪些公司", "排名", "排序", "最高", "最低", "对比",
    "比较", "全景", "分别", "横向", "前十", "前五", "行业平均", "中位数",
]

# 全景题在每家公司内部检索时，把口语化问题改写成更贴近年报标准章节的查询，
# 避免「哪家最高」「12 家」等词把召回带偏到非财务章节。
METRIC_HINTS = [
    (("营业收入", "营收", "收入增速", "营收增速"), "主要会计数据 2025年 2024年 营业收入 比上年同期增减"),
    (("归母净利润", "归属于上市公司股东的净利润", "净利润", "利润增速"), "主要会计数据 2025年 2024年 归属于上市公司股东的净利润 比上年同期增减"),
    (("毛利率", "毛利"), "主要财务指标 2025年 2024年 毛利率 比上年同期增减"),
    (("研发投入", "研发费用", "研发"), "研发投入 研发费用 占营业收入比例 2025年 2024年"),
    (("现金流", "经营活动产生的现金流量净额"), "主要会计数据 2025年 2024年 经营活动产生的现金流量净额"),
    (("总资产", "净资产"), "主要会计数据 2025年 2024年 总资产 归属于上市公司股东的净资产"),
    (("员工", "研发人员", "人数"), "员工情况 研发人员 数量 占比 2025年"),
    (("客户", "前五大客户", "前五名客户"), "前五名客户销售额 占年度销售总额比例"),
    (("产能", "产量", "销量", "产能利用率"), "产能 产量 销量 产能利用率 2025年"),
]

PANORAMA_NOISE_RE = [
    r"12\s*家", r"十二家", r"10\s*家", r"半导体上市公司", r"半导体公司", r"上市公司",
    r"分别是多少", r"分别是", r"分别", r"哪家最高", r"哪家最低", r"哪家亏损",
    r"哪几家公司", r"哪些公司", r"哪家公司", r"哪家", r"最高", r"最低", r"亏损",
    r"对比", r"比较", r"排名", r"排序", r"全景", r"请", r"一下", r"是多少", r"多少",
]


def build_panorama_query(question):
    """把全景问题改写成每家公司通用的年报检索查询。"""
    import re

    hints = []
    for keys, hint in METRIC_HINTS:
        if any(k in question for k in keys):
            if hint not in hints:
                hints.append(hint)
    cleaned = question
    for pat in PANORAMA_NOISE_RE:
        cleaned = re.sub(pat, " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ？?，、。")
    if hints:
        return " ".join(hints + ([cleaned] if cleaned else []))
    return cleaned or question


class Retriever:
    def __init__(self, index_dir, cache_dir):
        self.index_dir = index_dir
        self.chunks = []
        for line in open(f"{index_dir}/chunks.jsonl", encoding="utf-8"):
            self.chunks.append(json.loads(line))
        self.bm25 = BM25Index.load(f"{index_dir}/bm25.pkl")
        self.vector = VectorIndex.load(index_dir, cache_dir)
        self.n_docs = len(self.chunks)
        self.code_to_name = {}
        self.name_to_code = {}
        for ch in self.chunks:
            self.code_to_name[ch["code"]] = ch["company"]
            self.name_to_code[ch["company"]] = ch["code"]
        self.code_masks = {}
        self.doc_companies = np.array([ch["code"] for ch in self.chunks])
        for code in self.code_to_name:
            self.code_masks[code] = self.doc_companies == code

    # ------------------------------------------------------------------
    # 查询理解
    # ------------------------------------------------------------------
    def detect_companies(self, query):
        q_low = query.lower()
        found = []
        for code, aliases in ALIASES.items():
            if any(a.lower() in q_low for a in aliases):
                found.append(code)
        # 去掉被更长别名覆盖的误命中（如「中芯国际」不会重复命中）
        return [c for c in found if c in self.code_to_name]

    def is_panorama(self, query, detected=None):
        if detected is None:
            detected = self.detect_companies(query)
        if len(detected) >= 2:
            return True
        if len(detected) == 1:
            # 单个公司也可能问「与行业相比」，默认仍按单公司处理
            return False
        return any(k in query for k in PANORAMA_KEYWORDS)

    # ------------------------------------------------------------------
    # 基础检索
    # ------------------------------------------------------------------
    def _bm25(self, query, top_k, codes=None):
        flt = set(codes) if codes else None
        return self.bm25.search(query, top_k=top_k, company_filter=flt)

    def _vector(self, query, top_k, codes=None):
        mask = None
        if codes:
            mask = np.zeros(self.n_docs, dtype=bool)
            for c in codes:
                if c in self.code_masks:
                    mask |= self.code_masks[c]
        return self.vector.search(query, top_k=top_k, allowed_mask=mask)

    @staticmethod
    def _fuse(bm25_list, vec_list, k=60, w_bm25=0.5, w_vec=0.5):
        scores = {}
        detail = {}

        def add(lst, weight, source):
            for rank, (doc_id, raw_score) in enumerate(lst, 1):
                scores[doc_id] = scores.get(doc_id, 0.0) + weight / (k + rank)
                d = detail.setdefault(doc_id, {})
                d[f"{source}_rank"] = rank
                d[f"{source}_score"] = raw_score

        add(bm25_list, w_bm25, "bm25")
        add(vec_list, w_vec, "vector")
        ranked = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
        return ranked, detail

    def _hydrate(self, doc_id, final_score=None, detail=None, mode=None):
        ch = self.chunks[doc_id]
        d = dict(detail or {})
        return {
            "doc_id": doc_id,
            "chunk_id": ch["chunk_id"],
            "company": ch["company"],
            "code": ch["code"],
            "segment": ch["segment"],
            "report_year": ch["report_year"],
            "report_title": ch["report_title"],
            "chapter": ch["chapter"],
            "section": ch["section"],
            "page": ch["page"],
            "type": ch["type"],
            "header": ch["header"],
            "content": ch["content"],
            "source_url": ch["source_url"],
            "pdf_file": ch["pdf_file"],
            "scores": {
                "final": round(final_score, 6) if final_score is not None else None,
                "bm25": round(d.get("bm25_score", 0.0), 4),
                "vector": round(d.get("vector_score", 0.0), 4),
                "bm25_rank": d.get("bm25_rank"),
                "vector_rank": d.get("vector_rank"),
            },
        }

    def _hybrid_ranked(self, query, top_k, codes=None, pool=60):
        bm25 = self._bm25(query, pool, codes)
        vec = self._vector(query, pool, codes)
        fused, detail = self._fuse(bm25, vec)
        return fused, detail, bm25, vec

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    def retrieve(self, query, top_k=8, mode="hybrid", force_panorama=False, company=None):
        if company:
            code = company if company in self.code_to_name else self.name_to_code.get(company)
            if code:
                detected = [code]
                panorama = bool(force_panorama)
            else:
                detected = self.detect_companies(query)
                panorama = force_panorama or self.is_panorama(query, detected)
        else:
            detected = self.detect_companies(query)
            panorama = force_panorama or self.is_panorama(query, detected)
        if mode not in ("hybrid", "bm25", "vector"):
            mode = "hybrid"

        debug = {
            "query": query,
            "mode": mode,
            "detected_companies": [self.code_to_name[c] for c in detected],
            "panorama": panorama,
        }

        if panorama:
            return self._retrieve_panorama(query, top_k, mode, detected, debug)
        codes = detected if len(detected) == 1 else None

        if mode == "bm25":
            ranked = self._bm25(query, max(top_k, 60), codes)
            detail = {d: {"bm25_rank": r, "bm25_score": s} for r, (d, s) in enumerate(ranked, 1)}
            fused = [(d, 1.0 / (60 + r)) for r, (d, _) in enumerate(ranked, 1)]
        elif mode == "vector":
            ranked = self._vector(query, max(top_k, 60), codes)
            detail = {d: {"vector_rank": r, "vector_score": s} for r, (d, s) in enumerate(ranked, 1)}
            fused = [(d, 1.0 / (60 + r)) for r, (d, _) in enumerate(ranked, 1)]
        else:
            fused, detail, bm25, vec = self._hybrid_ranked(query, top_k, codes)
            debug["bm25_top"] = [(self.chunks[d]["chunk_id"], round(s, 3)) for d, s in bm25[:5]]
            debug["vector_top"] = [(self.chunks[d]["chunk_id"], round(s, 3)) for d, s in vec[:5]]

        results = [self._hydrate(d, s, detail.get(d)) for d, s in fused[:top_k]]
        debug["result_count"] = len(results)
        debug["scope"] = "single_company" if codes else "all_companies"
        return {"results": results, "debug": debug}

    def _retrieve_panorama(self, query, top_k, mode, detected, debug):
        codes = detected if len(detected) >= 2 else list(self.code_to_name.keys())
        company_query = build_panorama_query(query)
        debug["per_company_query"] = company_query
        per_company = OrderedDict()
        for code in codes:
            if mode == "bm25":
                ranked = self._bm25(company_query, 5, [code])
                per_company[code] = [
                    (d, 1.0 / (60 + r), {"bm25_rank": r, "bm25_score": s})
                    for r, (d, s) in enumerate(ranked, 1)
                ]
            elif mode == "vector":
                ranked = self._vector(company_query, 5, [code])
                per_company[code] = [
                    (d, 1.0 / (60 + r), {"vector_rank": r, "vector_score": s})
                    for r, (d, s) in enumerate(ranked, 1)
                ]
            else:
                fused, detail, _, _ = self._hybrid_ranked(company_query, 5, [code], pool=40)
                per_company[code] = [(d, s, detail.get(d, {})) for d, s in fused[:4]]

        # 交错合并：先每家第 1 条，再每家第 2 条……保证覆盖所有公司
        selected = []
        seen = set()
        for rank_idx in range(4):
            for code in codes:
                lst = per_company.get(code, [])
                if rank_idx < len(lst):
                    d, s, det = lst[rank_idx]
                    if d not in seen:
                        seen.add(d)
                        selected.append((d, s, dict(det, company_rank=rank_idx + 1)))
            if len(selected) >= top_k and rank_idx >= 1:
                break

        # 补充全局混合检索结果，避免仅依赖逐家公司检索
        if mode == "hybrid":
            global_fused, global_detail, _, _ = self._hybrid_ranked(query, top_k, None)
        elif mode == "bm25":
            gl = self._bm25(query, top_k, None)
            global_fused = [(d, 1.0 / (60 + r)) for r, (d, _) in enumerate(gl, 1)]
            global_detail = {d: {"bm25_rank": r, "bm25_score": s} for r, (d, s) in enumerate(gl, 1)}
        else:
            gl = self._vector(query, top_k, None)
            global_fused = [(d, 1.0 / (60 + r)) for r, (d, _) in enumerate(gl, 1)]
            global_detail = {d: {"vector_rank": r, "vector_score": s} for r, (d, s) in enumerate(gl, 1)}

        for d, s, det in selected:
            if d in global_detail:
                det = dict(det, **global_detail[d])
        for d, s in global_fused:
            if d not in seen:
                seen.add(d)
                selected.append((d, s, dict(global_detail.get(d, {}), source="global")))
            if len(selected) >= max(top_k, 8):
                break

        # 每家公司最多保留 3 个块，控制上下文长度
        count_by_code = {}
        final = []
        for d, s, det in selected:
            code = self.chunks[d]["code"]
            count_by_code[code] = count_by_code.get(code, 0) + 1
            if count_by_code[code] > 3:
                continue
            final.append(self._hydrate(d, s, det))
            if len(final) >= top_k:
                break

        debug["scope"] = "panorama"
        debug["companies_covered"] = sorted({r["company"] for r in final})
        debug["per_company_candidates"] = {
            self.code_to_name[c]: len(v) for c, v in per_company.items()
        }
        debug["result_count"] = len(final)
        return {"results": final, "debug": debug}


def source_display(r):
    """给前端/报告用的来源标签。"""
    sec = " / ".join(x for x in [r.get("chapter"), r.get("section")] if x)
    return f"{r['company']}（{r['code']}）《{r['report_year']}年年度报告》{sec} 第{r['page']}页"
