#!/usr/bin/env python3
"""把 results_raw.json 复核为 results.json 并生成 report.md。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

ANNOTATIONS = {
    "Q1": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "无事实错误。营业收入 67,323,192 千元（约 673.23 亿元）、同比 +16.5%、综合毛利率 21.6% 均与年报一致，并正确区分了综合毛利率 21.6% 与主营业务毛利率 21.9%。小问题：主会计数据表（第 8 页）融合排名第 15，未进入 top-12，但第 25/24 页正文与第 9 页财务指标表提供了相同数字，未影响作答。",
    },
    "Q2": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "核心事实正确：研发投入 7,277,149,612.81 元、占营业收入 18.49%、同比 +34.74%。措辞小瑕疵：回答把占比变化写成“上升 0.53%”，年报原表为“0.53%”列示、语义应为“0.53 个百分点”，不影响数字本身。",
    },
    "Q3": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "无错误。研发费用 9.15 亿元（915,030,216.00 元）、占营业收入 16.8%（明细表 16.77%）、研发技术人员 583 人及占比约 74.4% 均与年报一致，且正确说明研发投入全部费用化。",
    },
    "Q4": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "无事实错误，覆盖 2.5D 先进封装量产推进、长电微电子产能释放、XDFOI 平台、JSAC 汽车电子专线通线、研发投入 20.86 亿元及先进封装产销量等要点。迭代记录：最初 top-8 时，因第 11→12 页跨页续块（含“长电微电子产能释/放及…JSAC”）融合排名第 11，回答遗漏了长电微电子与 JSAC；把单公司默认召回扩大到 12 块后补齐。根因是切块按页切分，跨页句子被拆开。",
    },
    "Q5": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "问题要求的三部分均回答正确：300mm 硅片销量 2025 年 +27.01%、2023—2025 年均增长近 50%；研发投入 35,388.27 万元、占营收 9.52%；亏损原因涵盖价格下行、产能爬坡固定成本高、存货跌价及约 4 亿元商誉减值（新傲科技 2.8 亿元、Okmetic 1.3 亿元）。小问题：回答末尾称“资料中未包含 2025 年净利润/亏损金额”，实际年报第 8 页主要会计数据表有归母净利润 -150,750.66 万元，但该块未进 top-12（本题也未要求给出亏损金额）；若追问金额会漏答，属于检索覆盖缺口。",
    },
    "Q6": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "无错误。存储芯片营业收入 6,565,939,969.50 元、毛利率 42.84%、同比 +26.41%、毛利率 +2.57 个百分点均来自第 17 页主营业务分产品表；正文第 11 页的 26.41% 作为交叉验证。",
    },
    "Q7": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "无错误。研发人员 1,335 人、占比 72.75%、员工总数 1,835 人、新申请专利 141 项（发明 117、实用新型 7、PCT 17）均正确，并给出 1,335÷1,835≈72.75% 的校验。",
    },
    "Q8": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "无错误。12 家公司营业收入全部给出，且正确处理了单位差异（中芯国际千元、沪硅产业万元、其余为元），统一折算亿元后排名，最高为中芯国际（约 673.23 亿元）。",
    },
    "Q9": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "无错误。12 家营业收入同比增速全部正确，最高拓荆科技 58.87%、最低长电科技 8.09%，并正确注明北方华创使用同一控制下企业合并调整后口径 30.85%。表述小瑕疵：表中称中芯国际“原文未标单位”，实际可从第 24 页“67,323.2 百万元”与第 8 页数字相互印证为千元；不影响增速作答。",
    },
    "Q10": {
        "verdict": "正确",
        "score": 1.0,
        "error_analysis": "无错误。12 家归母净利润全部正确（含中芯国际千元、沪硅产业万元单位换算），正确指出最高为北方华创（约 55.22 亿元）、唯一亏损为沪硅产业（-150,750.66 万元，约 -15.08 亿元），并区分了中芯国际中国企业会计准则与国际准则口径。",
    },
}


def escape_md(s):
    return str(s or "").replace("|", "\\|").replace("\n", " ").strip()


def main():
    raw = json.loads((config.EVAL_DIR / "results_raw.json").read_text(encoding="utf-8"))
    info = json.loads((config.INDEX_DIR / "index_info.json").read_text(encoding="utf-8"))
    results = []
    for r in raw:
        ann = ANNOTATIONS.get(r["id"], {})
        item = dict(r)
        item["verdict"] = ann.get("verdict", "未复核")
        item["score"] = ann.get("score", 0.0)
        item["error_analysis"] = ann.get("error_analysis", "")
        results.append(item)

    summary = {
        "total_questions": len(results),
        "panorama_questions": sum(1 for r in results if r["panorama"]),
        "correct": sum(1 for r in results if r["verdict"] == "正确"),
        "partial": sum(1 for r in results if r["verdict"].startswith("部分")),
        "wrong": sum(1 for r in results if r["verdict"] == "错误"),
        "avg_retrieval_sec": round(sum(r["elapsed"]["retrieval_sec"] for r in results) / len(results), 2),
        "avg_total_sec": round(sum(r["elapsed"]["total_sec"] for r in results) / len(results), 2),
    }
    (config.EVAL_DIR / "results.json").write_text(
        json.dumps({"summary": summary, "index_info": info, "questions": results},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines = []
    lines.append("# 半导体年报 RAG 评测报告\n")
    lines.append(f"- 语料：12 家 A 股半导体公司 2025 年年度报告全文（2,761 页，{info['num_chunks']} 个检索块，{info['num_windows']} 个向量窗口）")
    lines.append(f"- 索引：BM25（jieba 搜索模式分词）+ 向量（{info['embedding_model']}，512 维，分窗 max-pool）；混合检索采用 RRF（k=60）")
    lines.append("- 回答模型：DeepSeek（Anthropic 兼容端点，以 `~/.claude/settings.json` 中的配置调用）")
    lines.append("- 评测口径：10 道题（7 道单公司题 + 3 道跨公司全景题）；标准答案逐题对照年报原文人工核对；")
    lines.append("  “关键事实”检查答案是否覆盖每个标准事实组；“证据命中”检查检索块中是否出现标准证据关键词（记录实际命中的块与页码）。\n")
    lines.append("## 总览\n")
    lines.append("| 题号 | 类型 | 范围 | 关键事实 | 证据命中 | 召回块数 | 结论 |")
    lines.append("|---|---|---|---|---|---|---|")
    type_cn = {
        "single_fact": "单公司·事实",
        "multi_fact": "单公司·多事实",
        "qualitative": "单公司·定性",
        "panorama": "跨公司全景",
    }
    for r in results:
        lines.append(
            f"| {r['id']} | {type_cn.get(r['type'], r['type'])} | {r['company'] or '12 家公司'} | "
            f"{r['fact_coverage']} | {r['evidence_coverage']} | {len(r['retrieved'])} | **{r['verdict']}** |"
        )
    lines.append("")
    lines.append(
        f"**汇总**：{summary['total_questions']} 题中 {summary['correct']} 题正确，"
        f"{summary['partial']} 题部分正确，{summary['wrong']} 题错误；"
        f"平均检索耗时 {summary['avg_retrieval_sec']}s，平均端到端耗时 {summary['avg_total_sec']}s。\n"
    )

    lines.append("## 逐题记录\n")
    for r in results:
        lines.append(f"### {r['id']} · {r['question']}\n")
        lines.append(f"- **类型**：{type_cn.get(r['type'], r['type'])}" + (f"（{r['company']}）" if r['company'] else "（12 家公司）"))
        lines.append(f"- **判定**：{r['verdict']}")
        lines.append(f"- **错误分析**：{r['error_analysis']}")
        lines.append(
            f"- **检索指标**：关键事实 {r['fact_coverage']}；证据命中 {r['evidence_coverage']}；"
            f"召回 {len(r['retrieved'])} 块；检索 {r['elapsed']['retrieval_sec']}s / 总 {r['elapsed']['total_sec']}s"
        )
        if r.get("debug", {}).get("per_company_query"):
            lines.append(f"- **全景逐公司检索改写**：`{r['debug']['per_company_query']}`")
        lines.append(f"\n**标准答案**：{r['gold_answer']}\n")
        lines.append("**系统回答**：\n")
        lines.append(r["answer"])
        lines.append("\n**证据命中详情**：\n")
        for ev in r["evidence_checks"]:
            if ev["hits"]:
                hit_desc = "；".join(
                    f"ref[{h['ref']}] 第{h['page']}页 命中 {', '.join(h['keywords'])}（{h['chunk_id']}）"
                    for h in ev["hits"]
                )
            else:
                hit_desc = "未命中"
            lines.append(f"- {ev['company']}（标准页码 {ev['gold_page']}，关键词 {ev['keywords']}）：{hit_desc}")
        lines.append("\n**召回块列表**：\n")
        lines.append("| # | chunk_id | 公司 | 页 | 章节 | 类型 | 融合分 | BM25 | 向量 | 内容摘要 |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for s in r["retrieved"]:
            sec = " / ".join(x for x in [s.get("chapter"), s.get("section")] if x) or "未分类"
            sc = s.get("scores") or {}
            bm25 = f"{sc.get('bm25', 0):.2f} (#{sc.get('bm25_rank')})" if sc.get("bm25_rank") else "—"
            vec = f"{sc.get('vector', 0):.3f} (#{sc.get('vector_rank')})" if sc.get("vector_rank") else "—"
            snippet = escape_md(s["content"].replace("\n", " ")[:90])
            lines.append(
                f"| {s['ref']} | `{s['chunk_id']}` | {s['company']} | {s['page']} | "
                f"{escape_md(sec)} | {'表格' if s['type'] == 'table' else '正文'} | "
                f"{sc.get('final', 0):.4f} | {bm25} | {vec} | {snippet}… |"
            )
        lines.append("")

    lines.append("## 迭代过程与错误复盘\n")
    lines.append(
        "1. **首轮全景检索失败（Q8/Q9/Q10）**：原始问题直接拿去做逐公司检索时，"
        "“12 家”“哪家最高”“哪家亏损”等口语词稀释了 BM25/向量查询，每家 top-4 大多落在行业讨论或收入分解正文，"
        "没有召回第 6~8 页的“主要会计数据”表。首轮结果为 Q8 证据覆盖 5/12、Q9 7/12、Q10 7/12，"
        "答案中多家公司只能写“资料未包含”。\n"
        "   **修复**：新增 `build_panorama_query()`，把全景问题改写成“主要会计数据 2025年 2024年 营业收入/归属于上市公司股东的净利润 比上年同期增减”，"
        "逐公司检索后交错合并（每家 2 块，共 24 块）。修复后三题证据覆盖均为 12/12，答案全部正确。\n"
        "2. **跨页切块导致长电科技遗漏要点（Q4）**：年报第 11 页末尾“长电微电子产能释”与第 12 页开头“放及配套能力建设……JSAC 完成通线”被按页切成两块，"
        "续块融合排名第 11，top-8 时未召回，回答漏掉这两点。**修复**：单公司默认召回从 8 块提高到 12 块，Q4 关键事实由 3/4 变为 4/4。"
        "更彻底的方案是对跨页同章节续块做相邻块扩展或按语义合并。\n"
        "3. **主要会计数据表偶尔排在 top-12 之外（Q1/Q5）**：问句同时含“营业收入+毛利率”时，主营分行业表或收入分解表因词匹配更集中排前，"
        "第 8 页主要会计数据表融合排名第 15。Q1 仍能由第 25/24 页正文与第 9 页指标表答对；Q5 则因此没拿到归母净利润 -150,750.66 万元"
        "（本题未要求该数字）。**改进方向**：对“主要会计数据/主要财务指标”章节做 metadata 加权，或做公司财报问题路由。\n"
        "4. **单位与口径差异**：中芯国际主要会计数据单位为千元、沪硅产业为万元、其余多为元；北方华创 2024 年数据有同一控制下企业合并调整前后口径。"
        "最终回答在 Q8/Q9/Q10 中主动统一折算亿元并注明口径；后续可在入库时标准化金额字段以进一步降低对 LLM 换算的依赖。\n"
        "5. **扫描页缺失**：中微公司前 17 页为图片型页面（无文字层），提取阶段被跳过，正文与财务章节（第 18 页起）完整，未影响本次评测题。\n"
    )
    (config.EVAL_DIR / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("summary:", summary)
    print("写入 results.json 与 report.md")


if __name__ == "__main__":
    main()
