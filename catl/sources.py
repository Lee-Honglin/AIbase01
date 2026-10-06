"""东方财富四个数据源的抓取与字段映射。

统一签名 ``fetch(session, cfg, since, until) -> List[Record]``，
便于编排层用同一个循环调用并做按源隔离。

接口一览（均实测可用，无需登录）：

* 个股研报 / 行业研报 / 策略  ``reportapi.eastmoney.com/report/list``  （服务端支持日期区间）
* 公告                        ``np-anotice-stock.eastmoney.com/api/security/ann``（需 Referer，客户端过滤日期）
* 新闻                        ``search-api-web.eastmoney.com/search/jsonp``（客户端过滤日期）
"""

import json
import logging
import re

from . import http
from .models import (
    CATEGORY_ANNOUNCEMENT,
    CATEGORY_INDIVIDUAL,
    CATEGORY_INDUSTRY,
    CATEGORY_NEWS,
    Record,
    announcement_uid,
    industry_uid,
    news_uid,
    report_uid,
)

log = logging.getLogger(__name__)

REPORT_URL = "https://reportapi.eastmoney.com/report/list"
ANNOUNCEMENT_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"
NEWS_URL = "https://search-api-web.eastmoney.com/search/jsonp"

ANNOUNCEMENT_REFERER = "https://data.eastmoney.com/"

TAG_RE = re.compile(r"<[^>]+>")
AUTHOR_SPLIT_RE = re.compile(r"[,，;；、]")


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------

def _norm_dt(raw):
    """归一化时间戳，返回 (published_at, published_date)。

    上游格式形如 ``2026-09-29 00:00:00.000``（带毫秒）或 ``2026-10-06 12:57:40``。
    """
    if not raw:
        return "", ""
    text = str(raw).strip().replace("T", " ")
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) == 10:                       # 只有日期
        text = text + " 00:00:00"
    return text, text[:10]


def strip_tags(text):
    return TAG_RE.sub("", text or "").strip()


def _split_authors(raw):
    """作者字段可能是 ``["11000283636.沈嘉婕"]`` 这种带数字前缀的列表。"""
    if not raw:
        return []
    parts = [raw] if isinstance(raw, str) else list(raw)
    authors = []
    for part in parts:
        name = str(part).strip()
        head, dot, tail = name.partition(".")
        if dot and head.isdigit() and tail.strip():
            name = tail.strip()
        if name and name not in authors:
            authors.append(name)
    return authors


def _clean(value):
    return str(value).strip() if value not in (None, "") else ""


# --------------------------------------------------------------------------
# 研报（个股 / 行业共用一套逻辑，仅 qType 与过滤参数不同）
# --------------------------------------------------------------------------

def _fetch_report_list(session, cfg, since, until, qtype, category, uid_fn):
    hcfg = cfg["http"]
    max_pages = int(hcfg.get("max_pages", 10))
    records = []
    page = 1
    total_pages = 1

    while page <= total_pages and page <= max_pages:
        params = {
            "cb": "c",
            "pageSize": 100,
            "pageNo": page,
            "qType": qtype,
            "beginTime": since.isoformat(),
            "endTime": until.isoformat(),
            "industryCode": "*",
            "industry": "*",
            "rating": "*",
            "ratingChange": "*",
            "fields": "",
            "orgCode": "",
            "code": "",
            "rcode": "",
        }
        if qtype == 0:
            params["code"] = str(cfg["ticker"])
        elif qtype == 1:
            params["industryCode"] = str(cfg["sources"].get("industry_code") or "*")

        data = http.get_json(session, REPORT_URL, hcfg, params=params)
        total_pages = int(data.get("TotalPage") or 1)

        for row in data.get("data") or []:
            record = _report_to_record(row, category, uid_fn)
            if record is not None:
                records.append(record)

        page += 1
        if page <= total_pages and page <= max_pages:
            http.polite_sleep(hcfg)

    log.debug("研报 qType=%s 取回 %d 条（共 %d 页）", qtype, len(records), total_pages)
    return records


def _report_to_record(row, category, uid_fn):
    info_code = _clean(row.get("infoCode"))
    if not info_code:
        return None

    published_at, published_date = _norm_dt(row.get("publishDate"))

    extra = {}
    for key in (
        "predictThisYearEps", "predictNextYearEps", "predictNextTwoYearEps",
        "predictThisYearPe", "predictNextYearPe", "predictNextTwoYearPe",
        "indvAimPriceT", "indvAimPriceL", "indvInduCode", "indvInduName",
        "attachPages", "sRatingName", "lastEmRatingName",
    ):
        value = _clean(row.get(key))
        if value:
            extra[key] = value

    rating = _clean(row.get("emRatingName"))
    return Record(
        uid=uid_fn(info_code),
        category=category,
        title=_clean(row.get("title")),
        published_at=published_at,
        published_date=published_date,
        # 用构造出的规范链接，而非接口返回的 encodeUrl（后者带跟踪参数）
        url_html="https://data.eastmoney.com/report/info/%s.html" % info_code,
        url_pdf="https://pdf.dfcfw.com/pdf/H3_%s_1.pdf" % info_code,
        summary=rating,
        publisher=_clean(row.get("orgSName")) or _clean(row.get("orgName")),
        authors=_split_authors(row.get("author") or row.get("researcher")),
        rating=rating,
        industry=_clean(row.get("indvInduName")),
        extra=extra,
    )


def fetch_individual_reports(session, cfg, since, until):
    """宁德时代个股研报。"""
    return _fetch_report_list(session, cfg, since, until,
                              qtype=0, category=CATEGORY_INDIVIDUAL,
                              uid_fn=report_uid)


def fetch_industry_reports(session, cfg, since, until):
    """电池行业研报（industryCode=1033），默认可配置为 ``*`` 表示不限行业。"""
    return _fetch_report_list(session, cfg, since, until,
                              qtype=1, category=CATEGORY_INDUSTRY,
                              uid_fn=industry_uid)


# --------------------------------------------------------------------------
# 公告
# --------------------------------------------------------------------------

def fetch_announcements(session, cfg, since, until):
    hcfg = cfg["http"]
    max_pages = int(hcfg.get("max_pages", 10))
    headers = {"Referer": ANNOUNCEMENT_REFERER}   # 缺这个头该接口会不稳定
    cutoff = since.isoformat()
    records = []
    reached_cutoff = False
    oldest = None

    for page in range(1, max_pages + 1):
        params = {
            "sr": -1,
            "page_size": 50,
            "page_index": page,
            "ann_type": "A",
            "client_source": "web",
            "stock_list": str(cfg["ticker"]),
            "f_node": 0,
            "s_node": 0,
        }
        data = http.get_json(session, ANNOUNCEMENT_URL, hcfg,
                             params=params, headers=headers)
        rows = (data.get("data") or {}).get("list") or []
        if not rows:
            break

        oldest = None
        for row in rows:
            record = _announcement_to_record(row)
            if record is None:
                continue
            records.append(record)
            if oldest is None or record.published_date < oldest:
                oldest = record.published_date

        # 该接口不支持日期区间，倒序翻页直到跨过窗口下界
        if oldest is not None and oldest < cutoff:
            reached_cutoff = True
            break
        http.polite_sleep(hcfg)

    if records and not reached_cutoff:
        log.warning("公告: 翻页已达上限 %d 页，最旧仅到 %s，未覆盖到窗口下界 %s，"
                    "本次可能漏内容；请调大 http.max_pages", max_pages, oldest, cutoff)

    kept = [r for r in records if r.published_date >= cutoff]
    log.debug("公告取回 %d 条，窗口内 %d 条（最旧 %s）", len(records), len(kept), oldest)
    return kept


def _announcement_ticker(row):
    """公告详情页链接里需要股票代码，优先取接口返回的。"""
    for code in row.get("codes") or []:
        value = _clean(code.get("stock_code"))
        if value:
            return value
    return "300750"


def _announcement_to_record(row):
    art_code = _clean(row.get("art_code"))
    if not art_code:
        return None

    published_at, published_date = _norm_dt(
        row.get("notice_date") or row.get("display_time")
    )
    columns = [_clean(c.get("column_name")) for c in (row.get("columns") or [])]
    columns = [c for c in columns if c]

    extra = {}
    if columns:
        extra["columns"] = columns
    codes = [_clean(c.get("stock_code")) for c in (row.get("codes") or [])]
    codes = [c for c in codes if c]
    if codes:
        extra["codes"] = codes

    return Record(
        uid=announcement_uid(art_code),
        category=CATEGORY_ANNOUNCEMENT,
        title=_clean(row.get("title")),
        published_at=published_at,
        published_date=published_date,
        url_html="https://data.eastmoney.com/notices/detail/%s/%s.html"
                 % (_announcement_ticker(row), art_code),
        url_pdf="https://pdf.dfcfw.com/pdf/H2_%s_1.pdf" % art_code,
        summary=", ".join(columns),
        extra=extra,
    )


# --------------------------------------------------------------------------
# 新闻
# --------------------------------------------------------------------------

def fetch_news(session, cfg, since, until):
    hcfg = cfg["http"]
    ncfg = cfg.get("news") or {}
    max_pages = int(ncfg.get("max_pages", 3))
    page_size = int(ncfg.get("page_size", 20))
    cutoff = since.isoformat()
    records = []
    reached_cutoff = False

    for page in range(1, max_pages + 1):
        inner = {
            "searchScope": "default",
            "sort": "time",
            "pageIndex": page,
            "pageSize": page_size,
            "preTag": "<em>",
            "postTag": "</em>",
        }
        payload = {
            "uid": "",
            "keyword": cfg["display_name"],
            "type": ["cmsArticleWebOld"],
            "client": "web",
            "clientType": "web",
            "clientVersion": "curr",
            "param": {"cmsArticleWebOld": inner},
        }
        params = {"cb": "cb", "param": json.dumps(payload, ensure_ascii=False)}
        data = http.get_json(session, NEWS_URL, hcfg, params=params)
        rows = ((data.get("result") or {}).get("cmsArticleWebOld")) or []
        if not rows:
            break

        oldest = None
        for row in rows:
            record = _news_to_record(row, cfg)
            if record is None:
                continue
            records.append(record)
            if oldest is None or record.published_date < oldest:
                oldest = record.published_date

        if oldest is not None and oldest < cutoff:
            reached_cutoff = True
            break
        http.polite_sleep(hcfg)

    # 翻页到上限仍未触及窗口下界 => 窗口没覆盖满，会静默漏内容。必须响亮地告警，
    # 否则「回看 14 天」会变成「实际只回看了 6 天」而无人察觉。
    if records and not reached_cutoff:
        log.warning("新闻: 翻页已达上限 %d 页，最旧仅到 %s，未覆盖到窗口下界 %s，"
                    "本次可能漏内容；请调大 news.max_pages 或 news.page_size",
                    max_pages, oldest, cutoff)

    kept = [r for r in records if r.published_date >= cutoff]
    log.debug("新闻取回 %d 条，窗口内 %d 条（最旧 %s）", len(records), len(kept), oldest)
    return kept


def _news_to_record(row, cfg):
    title = strip_tags(row.get("title"))
    url = _clean(row.get("url"))
    if not title or not url:
        return None

    ncfg = cfg.get("news") or {}
    aliases = [a for a in (cfg.get("aliases") or []) if a]
    title_hit = any(alias in title for alias in aliases)

    # 只有在标题没命中本公司别名时，才用排除词过滤 ——
    # 否则「宁德时代与宁德市政府签约」这类新闻会被「宁德市」误杀。
    if not title_hit:
        blob = title + " " + strip_tags(row.get("content"))
        for keyword in ncfg.get("exclude_keywords") or []:
            if keyword and keyword in blob:
                return None
        if ncfg.get("require_title_match"):
            return None

    content = strip_tags(row.get("content"))
    published_at, published_date = _norm_dt(row.get("date"))

    extra = {}
    if not title_hit:
        extra["mention_only"] = True     # 仅在正文提及，标题无关

    return Record(
        uid=news_uid(_clean(row.get("code")), url),
        category=CATEGORY_NEWS,
        title=title,
        published_at=published_at,
        published_date=published_date,
        url_html=url,
        url_pdf=None,
        summary=content[:200],
        publisher=_clean(row.get("mediaName")),
        extra=extra,
    )
