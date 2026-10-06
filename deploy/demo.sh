#!/bin/bash
# 宁德时代归档任务 —— 执行演示（可配合录屏使用）
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
NOISE='urllib3|NotOpenSSL|warnings.warn'

printf '\033[1m════ 宁德时代 300750 研报归档 · 执行演示 ════\033[0m\n'
echo "时间: $(date '+%Y-%m-%d %H:%M:%S')    目录: $(pwd)"
echo

printf '\033[1m── 1. 定时配置 (launchd) ─────────────────────────\033[0m\n'
launchctl print gui/$(id -u)/com.lihonglin.catl-digest 2>/dev/null \
  | grep -E '"Weekday"|"Hour"|"Minute"|last exit code' | sed 's/^/   /'
echo

printf '\033[1m── 2. 抓取过程 (dry-run，不写文件) ───────────────\033[0m\n'
$PY run_collect.py --dry-run 2>&1 | grep -vE "$NOISE"
echo

printf '\033[1m── 3. 正式执行 ───────────────────────────────────\033[0m\n'
start=$(date +%s)
$PY run_collect.py 2>&1 | grep -vE "$NOISE"
echo "   (耗时 $(( $(date +%s) - start )) 秒，详细日志见 logs/run.log)"
echo

printf '\033[1m── 4. 运行结果 ───────────────────────────────────\033[0m\n'
$PY - <<'PYEOF'
import json, collections, pathlib
d = json.load(open("data/meta/last_run.json"))
print("   状态=%s  新增=%s  抓取=%s  耗时=%ss"
      % (d["status"], d["new_count"], d["fetched_count"], d["duration_s"]))
for k, v in d["per_source"].items():
    print("     %-5s %3d 条" % (k, v["fetched"]))
idx = json.load(open("data/index/seen.json"))["records"]
print("   累计索引: %d 条" % len(idx))
print("     " + " · ".join("%s %d" % (k, v) for k, v in
                            sorted(collections.Counter(e["cat"] for e in idx.values()).items())))
pdfs = list(pathlib.Path("data/pdf").rglob("*.pdf"))
print("   PDF 全文: %d 份 (%.1f MB)" % (len(pdfs), sum(p.stat().st_size for p in pdfs) / 1048576))
PYEOF
echo

printf '\033[1m── 5. 当期归档文件 ───────────────────────────────\033[0m\n'
ls -la data/markdown/2026/10/*.md | sed 's/^/   /'
echo
head -7 data/markdown/2026/10/*.md | sed 's/^/   /'
echo

printf '\033[1m── 6. 打开 HTML 索引页 ───────────────────────────\033[0m\n'
echo "   open data/index.html"
open data/index.html
echo
printf '\033[1m════ 演示结束 ════\033[0m\n'
