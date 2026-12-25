#!/bin/bash
# 宁德时代归档任务 —— 完整执行演示
# 通过 launchd 触发真正的定时任务（与每周六 22:00 的自动执行走同一条路径），
# 展示：定时配置 → 触发 → 抓取日志 → 运行结果（含邮件发送）→ 归档文件 → HTML 索引页。
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
LABEL=com.lihonglin.catl-digest
UID_NUM=$(id -u)

printf '\033[1m════ 宁德时代 300750 研报归档 · 定时任务完整执行演示 ════\033[0m\n'
echo "时间: $(date '+%Y-%m-%d %H:%M:%S')    目录: $(pwd)"
echo

printf '\033[1m── 1. 定时任务配置 (launchd) ───────────────────────\033[0m\n'
launchctl print gui/$UID_NUM/$LABEL 2>/dev/null \
  | grep -E '"Weekday"|"Hour"|"Minute"|last exit code' | sed 's/^/   /'
echo "   （每周六 22:00 自动触发）"
echo

printf '\033[1m── 2. 通过 launchd 触发一次真实执行 ───────────────\033[0m\n'
BEFORE_LINES=$(wc -l < logs/run.log)
BEFORE_MT=$(stat -f %m data/meta/last_run.json 2>/dev/null || echo 0)
echo "   launchctl kickstart -k gui/$UID_NUM/$LABEL"
launchctl kickstart -k gui/$UID_NUM/$LABEL
echo "   已触发，等待任务完成..."
done_flag=0
for i in $(seq 1 120); do
  sleep 2
  MT=$(stat -f %m data/meta/last_run.json 2>/dev/null || echo 0)
  if [ "$MT" -gt "$BEFORE_MT" ]; then done_flag=1; break; fi
  if [ $((i % 3)) -eq 0 ]; then
    printf "   ... %ds  %s\n" $((i * 2)) "$(tail -1 logs/run.log 2>/dev/null | cut -c1-110)"
  fi
done
if [ "$done_flag" = "1" ]; then
  echo "   ✅ 任务执行完成（exit code: $(launchctl print gui/$UID_NUM/$LABEL 2>/dev/null | grep -m1 'last exit code' | awk '{print $NF}')）"
else
  echo "   ⚠️ 等待超时，请查看 logs/run.log"
fi
echo

printf '\033[1m── 3. 本次运行日志 ─────────────────────────────────\033[0m\n'
tail -n +$((BEFORE_LINES + 1)) logs/run.log | sed 's/^/   /'
echo
sleep 4

printf '\033[1m── 4. 运行结果 ─────────────────────────────────────\033[0m\n'
$PY - <<'PYEOF'
import json, collections, pathlib
d = json.load(open("data/meta/last_run.json"))
print("   运行时间: %s" % d["run_at"])
print("   状态=%s  新增=%s  抓取=%s  PDF=%s/%s  耗时=%ss"
      % (d["status"], d["new_count"], d["fetched_count"],
         d["pdf_ok"], d["pdf_fail"], d["duration_s"]))
email = d.get("email")
if email is None:
    print("   邮件: （未执行）")
elif email.get("sent"):
    print("   邮件: ✅ 已发送至 %s" % ", ".join(email.get("to", [])))
    print("         主题: %s" % email.get("subject", ""))
else:
    print("   邮件: ❌ %s" % email.get("error", "未知错误"))
for k, v in d.get("per_source", {}).items():
    print("     %-5s %3d 条   %s" % (k, v["fetched"], "ok" if v["ok"] else "失败"))
idx = json.load(open("data/index/seen.json"))["records"]
print("   累计索引: %d 条" % len(idx))
print("     " + " · ".join("%s %d" % (k, v) for k, v in
                            sorted(collections.Counter(e["cat"] for e in idx.values()).items())))
pdfs = list(pathlib.Path("data/pdf").rglob("*.pdf"))
print("   PDF 全文: %d 份 (%.1f MB)" % (len(pdfs), sum(p.stat().st_size for p in pdfs) / 1048576))
PYEOF
echo
sleep 8

printf '\033[1m── 5. 当期归档文件 ─────────────────────────────────\033[0m\n'
LATEST=$(ls -t data/markdown/*/*/*.md 2>/dev/null | head -1)
echo "   $LATEST"
head -7 "$LATEST" | sed 's/^/   /'
echo
sleep 6

printf '\033[1m── 6. 打开 HTML 索引页 ─────────────────────────────\033[0m\n'
echo "   open data/index.html"
open data/index.html
sleep 5

printf '\033[1m── 7. 打开刚发送的邮件 ─────────────────────────────\033[0m\n'
echo "   IMAP 读取邮箱里最新一封归档邮件，渲染后打开…"
$PY deploy/show_latest_mail.py 2>&1 | grep -vE "$NOISE"
sleep 10
echo
printf '\033[1m════ 演示结束 ════\033[0m\n'
