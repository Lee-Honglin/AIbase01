#!/usr/bin/env python3
"""宁德时代（300750）研报/公告/新闻自动归档 —— 主入口。

由 launchd 每周六 22:00 调用（``--scheduled``），也可手动运行。

流水线：抓取 -> 归一化 -> 去重 -> 下载 PDF -> 写 Markdown 归档 -> 更新索引。

退出码：
  0  全部数据源成功（即使当天零新增）
  1  部分或全部数据源失败，但运行已结束
  2  配置或 IO 致命错误
  3  未捕获的崩溃
"""

import argparse
import fcntl
import json
import logging
import logging.handlers
import os
import sys
import time
import traceback
import warnings
from datetime import date, datetime, timedelta
from pathlib import Path

# macOS 系统 Python 的 ssl 编译自 LibreSSL，urllib3 v2 会就此发一条警告。
# 它不影响 TLS 1.2 连接，但会污染 launchd.err.log —— 而那个文件要保持干净，
# 用来判断是否出现 TCC 写入被拒。必须在导入 requests 之前过滤掉。
warnings.filterwarnings(
    "ignore", message=r".*urllib3 v2 only supports OpenSSL.*")

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from catl import archive, dedupe, htmlindex, http, mailer, pdf, sources   # noqa: E402
from catl import config as cfgmod                              # noqa: E402
from catl.models import Record                                 # noqa: E402

log = logging.getLogger("catl.run")

EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_FATAL = 2
EXIT_CRASH = 3

TZ_NAME = "Asia/Shanghai"

# name          label       回看窗口配置项           配置开关              抓取函数
SOURCE_DEFS = [
    {"name": "reports", "label": "个股研报", "lookback": "reports_days",
     "config_key": "individual_reports", "fetch": sources.fetch_individual_reports},
    {"name": "industry", "label": "行业研报", "lookback": "reports_days",
     "config_key": "industry_reports", "fetch": sources.fetch_industry_reports},
    {"name": "announcements", "label": "公告", "lookback": "announcements_days",
     "config_key": "announcements", "fetch": sources.fetch_announcements},
    {"name": "news", "label": "新闻", "lookback": "news_days",
     "config_key": "news", "fetch": sources.fetch_news},
]

SOURCE_NAMES = [spec["name"] for spec in SOURCE_DEFS]


# --------------------------------------------------------------------------
# 基础设施
# --------------------------------------------------------------------------

def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="搜集宁德时代（300750）的研报/公告/新闻并归档到本地。")
    parser.add_argument("--config", help="配置文件路径（默认仓库根的 config.json）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只抓取并打印结果，不写任何文件、不下载 PDF")
    parser.add_argument("--no-pdf", action="store_true", help="跳过 PDF 下载")
    parser.add_argument("--no-email", action="store_true", help="跳过汇总邮件的发送")
    parser.add_argument("--source", action="append", choices=SOURCE_NAMES,
                        help="只运行指定的数据源，可重复；省略则按配置运行全部")
    parser.add_argument("--lookback", type=int,
                        help="覆盖所有数据源的回看天数（用于长时间停机后补跑）")
    parser.add_argument("--verbose", action="store_true", help="输出 DEBUG 日志")
    parser.add_argument("--scheduled", action="store_true",
                        help="由 launchd 调用时传入（非交互模式）")
    return parser.parse_args(argv)


def setup_logging(log_file, verbose, dry_run):
    root = logging.getLogger()
    root.handlers = []
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s",
                            datefmt="%Y-%m-%d %H:%M:%S")
    # 非交互（launchd）时只写文件，保持 launchd.err.log 干净，便于排查真实错误
    interactive = dry_run or sys.stderr.isatty()
    if not dry_run:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            str(log_file), maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    if interactive:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(fmt)
        root.addHandler(stream)


def acquire_lock(lock_path):
    """非阻塞文件锁：手动运行与定时运行相撞时，后者直接退出而不是并发写。"""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(str(lock_path), "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    handle.write("%d\n" % os.getpid())
    handle.flush()
    return handle


def write_json_atomic(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(str(tmp), str(path))


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

def run(cfg, paths, args):
    started = time.time()
    today = date.today()
    today_iso = today.isoformat()

    if args.dry_run:
        index = dedupe.empty_index()
        retry_list = []
    else:
        index = dedupe.load_index(paths["index_file"])
        retry_list = dedupe.retryable_pdf_entries(index)

    session = http.build_session()
    selected = set(args.source) if args.source else None

    results = []
    all_records = []

    for spec in SOURCE_DEFS:
        if selected is not None:
            if spec["name"] not in selected:
                continue
        elif not cfg.get("sources", {}).get(spec["config_key"], True):
            log.info("数据源 %s 已在配置中关闭，跳过", spec["label"])
            continue

        days = args.lookback or cfg.get("lookback", {}).get(spec["lookback"], 30)
        since = today - timedelta(days=int(days))
        began = time.time()
        try:
            records = spec["fetch"](session, cfg, since, today)
            results.append({"name": spec["label"], "ok": True, "days": int(days),
                            "fetched": len(records), "error": None,
                            "elapsed": time.time() - began})
            all_records.extend(records)
            log.info("数据源 %s: 抓取 %d 条（近 %d 天）", spec["label"], len(records), days)
        except Exception as exc:                       # 按源隔离，绝不中断整体运行
            log.error("数据源 %s 失败: %s\n%s", spec["label"], exc, traceback.format_exc())
            results.append({"name": spec["label"], "ok": False, "days": int(days),
                            "fetched": 0, "error": "%s: %s" % (type(exc).__name__, exc),
                            "elapsed": time.time() - began})

    ok_count = sum(1 for r in results if r["ok"])
    if ok_count == len(results) and results:
        status = "ok"
    elif ok_count > 0:
        status = "partial"
    elif results:
        status = "failed_all"
    else:
        status = "ok"                                   # 全部源被配置关闭

    failures = ["%s: %s" % (r["name"], r["error"]) for r in results if not r["ok"]]
    fetched_total = sum(r["fetched"] for r in results)

    new_records, skipped = dedupe.partition_new(all_records, index)
    if args.dry_run:
        return _finish_dry_run(cfg, results, all_records, new_records, skipped,
                               status, failures, started)

    # ---- 下载 PDF ----
    pdf_ok = pdf_fail = 0
    if not args.no_pdf and cfg.get("pdf", {}).get("enabled", True):
        hcfg = cfg["http"]
        pcfg = cfg.get("pdf", {})
        for record in new_records:
            if not record.needs_pdf:
                continue
            if pdf.download(session, record, paths["pdf_dir"], hcfg, pcfg,
                            referer="https://data.eastmoney.com/"):
                pdf_ok += 1
            else:
                pdf_fail += 1
            http.polite_sleep(hcfg)

    # ---- 归档 ----
    counts = {}
    for record in new_records:
        counts[record.category] = counts.get(record.category, 0) + 1

    windows_text = " · ".join("%s %d 天" % (r["name"], r["days"]) for r in results)
    counts_text = " · ".join("%s %d" % (k, v) for k, v in sorted(counts.items())) or "无"
    sources_text = " · ".join("%s %s" % (r["name"], "ok" if r["ok"] else "失败")
                              for r in results) or "无"
    pdf_total = pdf_ok + pdf_fail
    pdf_text = ("%d/%d 成功" % (pdf_ok, pdf_total)) if pdf_total else "无"

    if new_records:
        for record in new_records:
            dedupe.mark_seen(index, record, today_iso)

        meta = {
            "display_name": cfg.get("display_name", ""),
            "ticker": cfg.get("ticker", ""),
            "run_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "tz": TZ_NAME,
            "windows_text": windows_text,
            "counts_text": counts_text,
            "sources_text": sources_text,
            "pdf_text": pdf_text,
            "new_uids": [r.uid for r in new_records],
            "skipped": skipped,
            "failures": failures,
        }
        target = archive.daily_path(paths["markdown_dir"], today)
        link_style = cfg.get("archive", {}).get("pdf_link_style", "file")
        appended = archive.write_daily_file(
            target, archive.render_daily(today, new_records, meta,
                                         paths["markdown_dir"], paths["pdf_dir"],
                                         appendix=target.exists(),
                                         pdf_link_style=link_style))
        log.info("已写入归档 %s%s", target, "（追加）" if appended else "")
    elif cfg.get("archive", {}).get("write_empty_day_files", False):
        target = archive.daily_path(paths["markdown_dir"], today)
        archive.write_daily_file(target, "# %s 无新增\n" % today_iso)

    # ---- PDF 补偿重试（本次之前就失败的条目）----
    retried = []
    if not args.no_pdf and retry_list and cfg.get("pdf", {}).get("enabled", True):
        hcfg = cfg["http"]
        pcfg = cfg.get("pdf", {})
        for entry in retry_list:
            stub = Record(uid=entry["uid"], category=entry["cat"], title=entry["title"],
                          published_at=(entry["pdate"] + " 00:00:00").strip(),
                          published_date=entry["pdate"], url_html="",
                          url_pdf=entry["pdf_url"])
            ok = pdf.download(session, stub, paths["pdf_dir"], hcfg, pcfg,
                              referer="https://data.eastmoney.com/")
            dedupe.set_pdf_ok(index, entry["uid"], ok, stub.pdf_error)
            retried.append("%s %s" % (entry["uid"], "成功" if ok else "仍失败"))
            http.polite_sleep(hcfg)

    dedupe.save_index(paths["index_file"], index,
                      cfg.get("index", {}).get("retention_days", 400))

    # HTML 索引页：每次都重建（代价极小），避免与实际内容脱节。
    # 它只是展示层产物，失败不应影响归档与去重。
    if cfg.get("archive", {}).get("write_html_index", True):
        try:
            htmlindex.build(index, paths, cfg)
        except Exception as exc:
            log.warning("HTML 索引页生成失败（不影响归档）: %s", exc)

    # ---- 汇总邮件（每次运行都发，含无新增；失败不影响归档与退出码）----
    email_result = None
    if not args.no_email:
        md_path = archive.daily_path(paths["markdown_dir"], today)
        try:
            email_result = mailer.send_digest(cfg, today_iso, new_records, {
                "counts": counts,
                "fetched": fetched_total,
                "skipped": skipped,
                "pdf_text": pdf_text,
                "sources_text": sources_text,
                "failures": failures,
                "index_total": len(index.get("records") or {}),
                "markdown_path": str(md_path) if new_records else "",
                "index_path": str(paths.get("html_index", "")),
            })
        except Exception as exc:                 # mailer 内部已兜底，这里再保险一层
            log.warning("邮件步骤异常（不影响归档）: %s", exc)
            email_result = {"sent": False, "error": str(exc)[:300]}

    duration = time.time() - started
    entry = {
        "run_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S%z"),
        "status": status,
        "new_count": len(new_records),
        "fetched_count": fetched_total,
        "skipped_count": skipped,
        "per_source": {r["name"]: {"ok": r["ok"], "fetched": r["fetched"],
                                   "elapsed_s": round(r["elapsed"], 2)} for r in results},
        "pdf_ok": pdf_ok,
        "pdf_fail": pdf_fail,
        "pdf_retries": retried,
        "email": email_result,
        "duration_s": round(duration, 2),
        "errors": failures,
    }
    write_json_atomic(paths["meta_file"], entry)

    if new_records:
        log.info('run=%s sources=%d fetched=%d new=%d pdf=%d/%d status=%s duration=%.1fs',
                 today_iso, len(results), fetched_total, len(new_records),
                 pdf_ok, pdf_total, status, duration)
    else:
        log.info('run=%s sources=%d fetched=%d new=0 pdf=0 status=%s duration=%.1fs '
                 'msg="no new items"', today_iso, len(results), fetched_total,
                 status, duration)

    return EXIT_OK if status == "ok" else EXIT_PARTIAL


def _finish_dry_run(cfg, results, all_records, new_records, skipped, status,
                    failures, started):
    """dry-run：只打印，不写任何文件。"""
    print("")
    print("=== DRY RUN（未写入任何文件）===")
    for result in results:
        flag = "ok" if result["ok"] else "失败"
        line = "  %-6s %-8s 抓取 %3d 条（近 %d 天）%.1fs" % (
            flag, result["name"], result["fetched"], result["days"], result["elapsed"])
        if result["error"]:
            line += "  <- %s" % result["error"]
        print(line)
    print("  ----")
    print("  抓取合计 %d 条，过滤后新增 %d 条，已在库跳过 %d 条" % (
        len(all_records), len(new_records), skipped))
    by_category = {}
    for record in new_records:
        by_category.setdefault(record.category, []).append(record)
    for category, items in sorted(by_category.items()):
        print("  [%s] %d 条" % (category, len(items)))
        for record in items[:10]:
            print("      %s | %s | %s" % (record.published_date,
                                          record.publisher or "-",
                                          (record.title or "")[:48]))
        if len(items) > 10:
            print("      ... 其余 %d 条" % (len(items) - 10))
    if failures:
        print("  失败: %s" % "; ".join(failures))
    print("  用时 %.2fs，status=%s" % (time.time() - started, status))
    return EXIT_OK if status == "ok" else EXIT_PARTIAL


def main(argv=None):
    args = parse_args(argv)
    try:
        cfg = cfgmod.load_config(args.config)
        paths = cfgmod.resolve_all_paths(cfg)
    except cfgmod.ConfigError as exc:
        print("配置错误: %s" % exc, file=sys.stderr)
        return EXIT_FATAL

    setup_logging(paths["log_file"], args.verbose, args.dry_run)

    lock = None
    if not args.dry_run:
        lock = acquire_lock(paths["data_dir"] / "meta" / ".lock")
        if lock is None:
            log.info("已有另一次运行在进行中，本次退出")
            return EXIT_OK

    try:
        return run(cfg, paths, args)
    except Exception:
        log.critical("运行崩溃:\n%s", traceback.format_exc())
        return EXIT_CRASH
    finally:
        if lock is not None:
            try:
                fcntl.flock(lock, fcntl.LOCK_UN)
                lock.close()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
