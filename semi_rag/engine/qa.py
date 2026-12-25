"""检索增强问答：组织上下文、调用 LLM、输出带出处的答案。"""
import time

from . import llm

SYSTEM_PROMPT = """你是严谨的半导体行业研究助理，专门回答关于中国半导体上市公司年度报告的问题。
你必须严格遵守：
1. 只根据用户提供的【检索资料】回答，不得使用资料之外的知识编造事实或数字。
2. 每一个关键事实、数字、结论后面都必须标注资料编号，格式为 [1]、[2]（可多个，如 [1][3]）。
3. 涉及金额、比例、数量时保留原文口径与单位；若有同比变化请一并说明。
4. 跨公司对比/排名类问题：尽量用清晰的表格或分点列出每家公司，并确保每家公司都给出处；如果资料未覆盖某家公司，要明确写“资料未包含该公司”。
5. 如果需要计算（如排名、占比、增速），先写清计算依据，再给结果。
6. 资料不足以回答时，直接说明“资料未包含足够信息”，不要猜测。"""


def build_context(results):
    lines = []
    for i, r in enumerate(results, 1):
        sec = " / ".join(x for x in [r.get("chapter"), r.get("section")] if x)
        lines.append(
            f"[{i}] 公司：{r['company']}（{r['code']}）｜章节：{sec or '未分类'}｜"
            f"页码：第{r['page']}页｜类型：{'表格' if r['type'] == 'table' else '正文'}\n"
            f"{r['content']}"
        )
    return "\n\n".join(lines)


def extractive_answer(results):
    """无 LLM 时的降级回答：直接给出最相关的检索片段。"""
    if not results:
        return "未检索到相关资料。"
    lines = ["（当前未配置或无法调用 LLM，以下直接展示最相关的原文片段）"]
    for i, r in enumerate(results[:5], 1):
        snippet = r["content"].replace("\n", " ")
        if len(snippet) > 260:
            snippet = snippet[:260] + "…"
        lines.append(f"{i}. {r['company']} 第{r['page']}页：{snippet} [{i}]")
    return "\n".join(lines)


def ask(retriever, question, company=None, top_k=None, mode="hybrid", use_llm=True):
    t0 = time.time()
    # 先探测范围以决定默认 top_k（全景题需要覆盖更多公司）
    detected = retriever.detect_companies(question) if not company else []
    panorama = retriever.is_panorama(question, detected) if not company else False
    if top_k is None:
        top_k = max(12, 2 * len(retriever.code_to_name)) if panorama else 12

    retrieval = retriever.retrieve(
        question, top_k=top_k, mode=mode, force_panorama=panorama, company=company
    )
    results = retrieval["results"]
    debug = retrieval["debug"]
    t_ret = time.time()

    llm_error = None
    answer = ""
    if use_llm and results:
        context = build_context(results)
        scope_note = (
            "这是跨公司全景问题，资料来自多家公司，请务必逐家核对、不要遗漏，也不要把某家公司的数字安到另一家头上。"
            if debug.get("panorama")
            else "这是单公司/通用问题，请优先依据最相关的资料作答。"
        )
        user_prompt = (
            f"问题：{question}\n\n{scope_note}\n\n"
            f"【检索资料】\n{context}\n\n"
            "请用中文作答，所有关键结论后标注 [编号]。"
        )
        try:
            answer = llm.chat(SYSTEM_PROMPT, user_prompt)
        except Exception as exc:  # noqa: BLE001
            llm_error = f"{type(exc).__name__}: {exc}"
    if not answer:
        answer = extractive_answer(results)

    sources = []
    for i, r in enumerate(results, 1):
        s = {k: r[k] for k in (
            "chunk_id", "company", "code", "segment", "report_year", "report_title",
            "chapter", "section", "page", "type", "header", "content", "source_url", "pdf_file",
        )}
        s["ref"] = i
        s["scores"] = r["scores"]
        sources.append(s)

    return {
        "question": question,
        "answer": answer,
        "sources": sources,
        "debug": debug,
        "llm_error": llm_error,
        "elapsed": {
            "retrieval_sec": round(t_ret - t0, 2),
            "total_sec": round(time.time() - t0, 2),
        },
    }
