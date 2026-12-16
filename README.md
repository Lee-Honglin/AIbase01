# 宁德时代（300750）研报自动归档

每周六 22:00 自动搜集宁德时代的**个股研报、行业研报、公告、新闻**，归档成 Markdown
并把 PDF 原文下载到本地，同时生成可点击的 HTML 索引页。数据源为东方财富的公开接口，无需账号。

## 快速开始

```bash
cd ~/Documents/codebase/AIbase01

# 安装依赖（仅 requests 一个）
python3 -m venv .venv
.venv/bin/python -m pip install -U pip
.venv/bin/python -m pip install -r requirements.txt

# 试运行：只抓取和打印，不写文件
.venv/bin/python run_collect.py --dry-run

# 正式运行一次
.venv/bin/python run_collect.py
```

## 定时任务

已注册为 launchd 代理 `com.lihonglin.catl-digest`，**每周六 22:00** 触发。

```bash
# 查看状态（应显示 Weekday 6 / Hour 22 / Minute 0）
launchctl print gui/$(id -u)/com.lihonglin.catl-digest

# 立刻手动触发一次（不必等到周六）
launchctl kickstart -k gui/$(id -u)/com.lihonglin.catl-digest

# 卸载 / 重新装载（改完 plist 必须重载，不会热更新）
launchctl bootout  gui/$(id -u)/com.lihonglin.catl-digest
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.lihonglin.catl-digest.plist
```

**关于睡眠**：若周六 22:00 时机器在睡眠，launchd 会在**唤醒后补跑一次**（cron 没有这个行为，
会直接漏掉）。配合下面的回看窗口，闭盖一两周也能一次补齐。

**改执行频率时注意**：回看窗口必须**大于运行间隔**。每周跑一次而窗口只有 3 天的话，
两次运行之间那 4 天的内容会被永久漏掉。改完 plist 也要同步检查 `config.json` 的 `lookback`。

**关于 TCC（重要）**：本项目位于 `~/Documents`，该目录受 macOS TCC 保护。
launchd 进程默认读不到里面的 venv 与脚本，会在 **Python 启动阶段**就报
`PermissionError: Operation not permitted`（连 `pyvenv.cfg` 都读不了）。

解决办法是给解释器授予「完全磁盘访问」：

1. 打开 **系统设置 → 隐私与安全性 → 完全磁盘访问**
2. 点 `+`，按 `⌘⇧G`，粘贴：
   `/Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9/bin/python3.9`
3. 选中并开启开关
4. 重载代理（`bootout` 后 `bootstrap`，见上）再触发一次

> ⚠️ 授权范围说明：venv 的 `python` 只是指向系统 CommandLineTools Python 的符号链接，
> 所以这条授权等于放开了**该解释器执行的所有脚本**的磁盘访问权限，范围较宽。
> 若想避免这个宽授权，把项目移到 `~/Documents` 之外（如 `~/codebase/`）即可，无需任何授权。

## 归档结构

```
data/
├── index.html                       # 可点击的总索引页（浏览器打开）
├── markdown/2026/10/2026-10-10.md   # 每期归档（按运行日期命名，按类别分节）
├── pdf/reports/2026-09-29_AP...400_群益证券.pdf
├── pdf/announcements/2026-10-01_AN...123.pdf
├── index/seen.json                  # 去重索引（同时是索引页的数据源）
└── meta/last_run.json               # 最近一次运行的审计快照
logs/
├── run.log                          # 滚动日志（5MB × 5）
├── launchd.out.log
└── launchd.err.log                  # 正常情况下应为空
```

## 浏览归档

- **总索引页**：浏览器打开 `data/index.html`。全部条目按日期倒序排列，支持按类别筛选
  和关键词搜索，点 PDF 直接在系统预览里打开。完全自包含（无外部依赖），离线可用。
- **每期归档**：`data/markdown/YYYY/MM/YYYY-MM-DD.md`（以运行日期命名），适合阅读与 git diff。

## 设计要点

**回看窗口 × 去重索引**是抗漏跑的核心。每次查询的不是「今天」，而是
`[今天 − N, 今天]`（研报 30 天 / 公告 14 天 / 新闻 14 天），再由 `seen.json`
剔除已归档项。于是：

- 每个窗口都大于运行间隔（7 天），不会出现两次运行之间的盲区；
- 漏跑一两周 → 下次运行自动补齐，且各条落到它自己发布日期的桶里；
- 重复运行 → 一条都不会重复归档。

**空结果的处理**。研报发布是爆发式的（集中在财报季），实测过去一年仅 37 篇，
仍可能出现某次运行零新增。此时程序不生成任何 Markdown 文件（避免一堆空文件
破坏 `ls`/`grep` 浏览），只在 `logs/run.log` 和 `data/meta/last_run.json` 留审计痕迹。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 全部数据源成功（即使零新增） |
| 1 | 部分或全部数据源失败，但运行已结束 |
| 2 | 配置或 IO 致命错误 |
| 3 | 未捕获的崩溃 |

## 常用参数

```bash
run_collect.py --dry-run              # 只抓取打印，零写入零下载
run_collect.py --no-pdf               # 跳过 PDF 下载
run_collect.py --no-email             # 跳过汇总邮件
run_collect.py --source reports       # 只跑某个源（reports/industry/announcements/news）
run_collect.py --lookback 90          # 覆盖回看天数，长停机后补跑用
run_collect.py --verbose              # DEBUG 日志
```

## 邮件推送

每次运行结束后（含零新增）都会往邮箱发一封汇总邮件，内容包括：

- **AI 要点总结**（约 150-300 字）—— 调用本机 `~/.claude/settings.json` 里的 DeepSeek API 生成
- **本期概览** —— 新增 / 抓取 / PDF / 数据源状态 / 累计归档
- **分类清单** —— 个股研报、行业研报、公告、新闻的标题与机构、评级、日期、原文链接

### 凭据配置

账号与授权码不写进仓库，放在 `~/.config/catl-digest/mail.env`（权限 600）：

```bash
CATL_SMTP_USER=你的邮箱@example.com   # 例如复旦邮箱（腾讯企业邮）
CATL_SMTP_PASS=授权码或邮箱密码
CATL_MAIL_TO=收件邮箱@example.com
CATL_SMTP_HOST=smtp.exmail.qq.com     # 腾讯企业邮；QQ 邮箱用 smtp.qq.com
```

可选：`CATL_MAIL_FROM`（默认同 `CATL_SMTP_USER`）；
`CATL_LLM_API_KEY` / `CATL_LLM_BASE_URL` / `CATL_LLM_MODEL`（默认自动从 `~/.claude/settings.json` 读取）。

邮件发送失败不会影响归档：只记 WARNING 日志，并把结果记录在
`data/meta/last_run.json` 的 `email` 字段里。

## 配置（config.json）

主要可调项：

- `lookback` — 各源回看天数窗口
- `sources.industry_code` — 行业研报的行业代码，`1033` 是「电池」，`*` 表示不限
- `news.require_title_match` — **默认 `true`**：只保留标题直接提到
  「宁德时代/CATL/300750」的新闻。实测 14 天窗口内 480 条里仅 93 条标题命中，
  其余是「早报」「港股速报」这类仅在正文提及的泛市场新闻。设为 `false` 可保留全部
- `news.exclude_keywords` — 仅在标题未命中公司别名时生效，避免误杀
  「宁德时代与宁德市政府签约」这类新闻
- `pdf.enabled` / `pdf.skip_existing` — PDF 下载开关与幂等
- `archive.write_empty_day_files` — 设为 `true` 则零新增的日子也写一行心跳文件
- `archive.write_html_index` — 是否生成 `data/index.html` 总索引页（默认 `true`）
- `archive.pdf_link_style` — 归档里 PDF 链接的形式：
  - `file`（默认）— 绝对 `file://` URI，点击即在系统默认应用里打开，**不受归档文件自身位置影响**
  - `relative` — 相对路径，可随归档一起搬迁/同步，但需要打开它的程序支持解析相对链接
- `email.enabled` — 是否发送汇总邮件（默认 `true`）
- `email.credentials_file` — 凭据文件路径（默认 `~/.config/catl-digest/mail.env`）
- `email.max_list_items` — 每类最多列出多少条（默认 20，其余见索引页）
- `email.ai_summary.enabled` / `email.ai_summary.model` — AI 要点总结开关与模型（默认 `deepseek-chat`）
- `paths.*` — 所有输出路径（相对路径锚定仓库根，不依赖 CWD）

## 排障

**定时任务没跑** → `launchctl print gui/$(id -u)/com.lihonglin.catl-digest` 看
`last exit code`；`tail logs/run.log` 看有没有当晚的记录。

**`launchd.err.log` 里出现 `Operation not permitted`** → TCC 拦截。按上面
「关于 TCC」一节给解释器授予完全磁盘访问，或把项目移出 `~/Documents`。

**移动了项目目录之后** → 归档里的 `file://` PDF 链接会全部失效（它们绑定绝对路径）。
把 `config.json` 的 `archive.pdf_link_style` 改成 `relative` 可避免这个问题。
另外 git 不受影响（仓库里不存绝对路径），但 **venv 会坏**：
`.venv/bin/pip` 的 shebang 和 `.venv/bin/activate` 里的 `VIRTUAL_ENV` 都是绝对路径，
移动后指向旧位置。现象是 `.venv/bin/python` 仍可用，但 `.venv/bin/pip` 和
`source .venv/bin/activate` 失败。重建即可：

```bash
rm -rf .venv && python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

**中文变乱码** → `catl/http.py` 里必须用 `resp.content.decode("utf-8")`，
不能用 `resp.text`（东方财富部分接口不返回 charset，requests 会按 ISO-8859-1 解码）。

**磁盘占用** → 财报季单个月份可能新增几十份 PDF、约 50–80MB。
`du -sh data` 查看；`config.json` 的 `index.retention_days` 控制索引保留期。

## 合规

数据来自东方财富公开页面，仅作个人研究归档之用。程序已内置请求间隔抖动
（`http.min_delay`/`max_delay`）与失败退避，请勿调低频率或用于二次分发。
