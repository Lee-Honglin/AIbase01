"""中文分词与 BM25 专用 tokenizer。"""
import re

import jieba

_READY = False

EXTRA_WORDS = [
    "中芯国际", "华虹公司", "华虹半导体", "北方华创", "中微公司", "拓荆科技",
    "韦尔股份", "豪威集团", "兆易创新", "澜起科技", "紫光国微", "长电科技",
    "沪硅产业", "圣邦股份", "半导体", "晶圆代工", "晶圆", "刻蚀", "薄膜沉积",
    "光刻", "清洗设备", "封装测试", "先进封装", "硅片", "光刻胶", "存储芯片",
    "射频芯片", "模拟芯片", "接口芯片", "功率半导体", "研发投入", "研发费用",
    "营业收入", "归母净利润", "净利润", "毛利率", "经营活动产生的现金流量净额",
    "前五名客户", "前五大客户", "产能利用率", "在建工程", "募投项目",
    "国家集成电路产业投资基金", "大基金", "董监高", "员工人数", "政府补助",
]

STOPWORDS = {
    "的", "了", "和", "与", "及", "在", "是", "为", "对", "于", "将", "有", "也",
    "等", "中", "其", "该", "本", "并", "或", "从", "到", "由", "被", "把", "而",
    "且", "则", "之", "以", "及", "上", "下", "内", "外", "后", "前", "各", "每",
    "我们", "公司", "报告", "年度", "年度报告", "情况", "相关", "主要", "多少",
    "什么", "哪些", "哪家", "是否", "如何", "请问", "一下", "分别", "以及", "其中",
    "年", "月", "日", "元", "万元", "币种", "人民币", "一", "二", "三", "四", "五",
    "六", "七", "八", "九", "十", "个", "家", "位", "名", "较", "约", "共", "合计",
}

_TOKEN_RE = re.compile(r"[一-鿿]+|[a-zA-Z]+|[0-9]+(?:\.[0-9]+)?%?")
_COMMA_NUM_RE = re.compile(r"(?<=\d),(?=\d)")


def init():
    global _READY
    if _READY:
        return
    for w in EXTRA_WORDS:
        jieba.add_word(w, freq=200000)
    _READY = True


def tokenize(text):
    """返回 token 列表：中文用 jieba 搜索模式，英文/数字按原样小写保留。"""
    init()
    text = _COMMA_NUM_RE.sub("", (text or "").lower())
    tokens = []
    for m in _TOKEN_RE.finditer(text):
        seg = m.group(0)
        if "一" <= seg[0] <= "鿿":
            for tok in jieba.lcut_for_search(seg):
                tok = tok.strip()
                if tok and tok not in STOPWORDS:
                    tokens.append(tok)
        else:
            if seg not in STOPWORDS:
                tokens.append(seg)
    return tokens
