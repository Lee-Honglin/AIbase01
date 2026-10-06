"""统一的内容记录模型与 UID 生成。

四个数据源（个股研报 / 行业研报 / 公告 / 新闻）的返回结构各不相同，
统一归一化成 Record 之后，下游的去重、归档、PDF 下载只认这一个结构。
"""

import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

CATEGORY_INDIVIDUAL = "个股研报"
CATEGORY_INDUSTRY = "行业研报"
CATEGORY_ANNOUNCEMENT = "公告"
CATEGORY_NEWS = "新闻"

# 归档文件与摘要里的固定展示顺序
CATEGORY_ORDER = [
    CATEGORY_INDIVIDUAL,
    CATEGORY_INDUSTRY,
    CATEGORY_ANNOUNCEMENT,
    CATEGORY_NEWS,
]


@dataclass
class Record:
    """一条归一化后的内容记录。"""

    uid: str
    category: str
    title: str
    published_at: str          # "YYYY-MM-DD HH:MM:SS"
    published_date: str        # "YYYY-MM-DD"，决定归档到哪一天
    url_html: str              # 人工阅读页
    url_pdf: Optional[str] = None
    summary: str = ""
    publisher: str = ""
    authors: List[str] = field(default_factory=list)
    rating: str = ""
    industry: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    # 下载后回填
    pdf_local_path: Optional[str] = None
    pdf_size: Optional[int] = None
    pdf_ok: Optional[bool] = None
    pdf_error: Optional[str] = None

    @property
    def needs_pdf(self):
        return bool(self.url_pdf)


# --------------------------------------------------------------------------
# UID：去重主键。加前缀既便于人工阅读索引，也能在东方财富改变 ID 规则时避免碰撞。
# --------------------------------------------------------------------------

def report_uid(info_code):
    return "report:" + str(info_code)


def industry_uid(info_code):
    return "industry:" + str(info_code)


def announcement_uid(art_code):
    return "ann:" + str(art_code)


def news_uid(code, url):
    """新闻 UID。

    code 为空时**必须**回退到 url 的 sha1 —— 否则多条不同文章的 UID 会塌缩成同一个，
    导致除第一条外全部被去重逻辑静默丢弃。这是本工具最危险的一个陷阱。
    """
    if code:
        return "news:" + str(code)
    digest = hashlib.sha1((url or "").encode("utf-8")).hexdigest()
    return "news:sha1:" + digest
