#!/usr/bin/env python3
"""从巨潮资讯网（cninfo.com.cn，深沪交易所指定信息披露网站）下载半导体公司年报全文。

流程：
1. topSearch 接口用证券代码换取 orgId；
2. hisAnnouncement/query 按代码 + 年份检索年度报告；
3. 过滤摘要/英文版/公告/问询回复等，选出正式年报（优先修订版）；
4. 从 static.cninfo.com.cn 下载 PDF 并写入 data/pdf/reports_manifest.json。

用法：
    python scripts/download_reports.py            # 下载缺失的年报
    python scripts/download_reports.py --force    # 重新下载
"""
import argparse
import hashlib
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

SEARCH_URL = "https://www.cninfo.com.cn/new/information/topSearch/query"
QUERY_URL = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
BASE_STATIC = "https://static.cninfo.com.cn/"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Referer": "https://www.cninfo.com.cn/",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
}

EXCLUDE_WORDS = [
    "摘要", "英文", "English", "港股", "公告", "提示性", "预披露", "问询",
    "回复", "审计", "意见", "监事会", "董事会", "社会责任", "ESG", "环境",
    "内部控制", "取消", "更正", "补充", "延期", "致歉", "说明", "核查",
    "保荐", "持续督导", "募集资金",
]


def _looks_like_annual_report(title, year):
    clean = title.replace("<em>", "").replace("</em>", "")
    if f"{year}" not in clean or "年度报告" not in clean:
        return False
    if any(w in clean for w in EXCLUDE_WORDS):
        return False
    # 必须是「XXXX年年度报告」或带公司前缀/修订版后缀的正式年报
    return "年年度报告" in clean


def _rank_title(title):
    """修订版优先（内容最新），其次标题越短越像正式版。"""
    clean = title.replace("<em>", "").replace("</em>", "")
    return (0 if "修订" in clean else 1, len(clean))


def lookup_org_id(session, code):
    resp = session.post(SEARCH_URL, data={"keyWord": code, "maxNum": 10}, timeout=20)
    resp.raise_for_status()
    candidates = resp.json()
    if isinstance(candidates, dict):
        candidates = candidates.get("keyBoardList") or []
    for item in candidates:
        if str(item.get("code")) == code and item.get("category") == "A股":
            return item["orgId"], item.get("zwjc", "")
    raise RuntimeError(f"未找到 {code} 的 orgId: {candidates}")


def search_annual_report(session, code, org_id, year):
    column = "sse" if code.startswith(("6", "9")) else "szse"
    params = {
        "pageNum": 1,
        "pageSize": 30,
        "column": column,
        "tabName": "fulltext",
        "plate": "",
        "stock": f"{code},{org_id}",
        "searchkey": "年度报告",
        "secDate": f"{year + 1}-01-01~{year + 1}-12-31",
        "tdate": "",
        "type": "",
        "trade": "",
        "seDate": "",
        "sortName": "",
        "sortType": "",
        "isHLtitle": "true",
    }
    resp = session.post(QUERY_URL, data=params, timeout=25)
    resp.raise_for_status()
    payload = resp.json()
    candidates = []
    for ann in payload.get("announcements") or []:
        if _looks_like_annual_report(ann.get("announcementTitle", ""), year):
            candidates.append(ann)
    if not candidates:
        raise RuntimeError(f"{code} 未检索到 {year} 年年度报告")
    candidates.sort(key=lambda a: _rank_title(a["announcementTitle"]))
    return candidates[0]


def download_file(session, url, dest, retries=3):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, retries + 1):
        try:
            with session.get(url, timeout=120, stream=True) as resp:
                resp.raise_for_status()
                total = 0
                with open(tmp, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=256 * 1024):
                        if chunk:
                            fh.write(chunk)
                            total += len(chunk)
            if total < 50_000:
                raise RuntimeError(f"文件过小 ({total} bytes)")
            tmp.replace(dest)
            return total
        except Exception as exc:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            if attempt == retries:
                raise
            print(f"  第 {attempt} 次下载失败：{exc}，重试...")
            time.sleep(2 * attempt)
    return 0


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="即使已存在也重新下载")
    args = parser.parse_args()

    config.PDF_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path = config.PDF_DIR / "reports_manifest.json"
    manifest = {}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    session = requests.Session()
    session.headers.update(HEADERS)
    year = config.REPORT_YEAR
    failures = []

    for idx, company in enumerate(config.COMPANIES, 1):
        code, name = company["code"], company["name"]
        key = code
        try:
            org_id, zwjc = lookup_org_id(session, code)
            ann = search_annual_report(session, code, org_id, year)
            title = ann["announcementTitle"].replace("<em>", "").replace("</em>", "")
            adj_url = ann["adjunctUrl"].lstrip("/")
            url = BASE_STATIC + adj_url
            # 文件名：代码_公司简称_年份年报.pdf
            filename = f"{code}_{company['short']}_{year}年报.pdf"
            dest = config.PDF_DIR / filename
            existing = manifest.get(key)
            if (
                not args.force
                and dest.exists()
                and existing
                and existing.get("url") == url
                and dest.stat().st_size == existing.get("bytes")
            ):
                print(f"[{idx:02d}] 跳过（已存在）{filename}  {dest.stat().st_size/1e6:.1f} MB")
                continue
            print(f"[{idx:02d}] 下载 {name}({code})：《{title}》")
            size = download_file(session, url, dest)
            manifest[key] = {
                "code": code,
                "name": name,
                "listed_name": zwjc,
                "segment": company["segment"],
                "report_year": year,
                "report_type": "annual",
                "title": title,
                "announcement_date": datetime.fromtimestamp(
                    ann["announcementTime"] / 1000
                ).strftime("%Y-%m-%d") if ann.get("announcementTime") else "",
                "url": url,
                "source": "巨潮资讯网 cninfo.com.cn",
                "file": filename,
                "bytes": size,
                "sha256": sha256(dest),
                "downloaded_at": datetime.now().isoformat(timespec="seconds"),
            }
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(f"     -> {filename}  {size/1e6:.1f} MB")
            time.sleep(0.6)
        except Exception as exc:  # noqa: BLE001
            failures.append((code, name, str(exc)))
            print(f"[{idx:02d}] 失败 {name}({code}): {exc}")

    print(f"\n完成：成功 {len(manifest)} / {len(config.COMPANIES)}，失败 {len(failures)}")
    for f in failures:
        print("  失败:", f)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
