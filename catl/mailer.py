"""邮件推送：每期采集完成后，把汇总结果发到用户邮箱。

组成：
    * 规则汇总 —— 按类别列出本期新增（标题、机构、评级、日期等）
    * AI 要点   —— 调用本机已配置的 DeepSeek API 生成 150-300 字要点总结
    * SMTP 发送 —— 腾讯企业邮 / QQ 邮箱（smtp.exmail.qq.com:465 SSL），仅用标准库 smtplib

凭据不写进仓库：从 ~/.config/catl-digest/mail.env 读取（chmod 600）：
    CATL_SMTP_USER=你的邮箱@example.com
    CATL_SMTP_PASS=邮箱授权码/密码
    CATL_MAIL_TO=收件邮箱@example.com
可选：
    CATL_SMTP_HOST=smtp.exmail.qq.com   # 默认读 config.json 的 email.smtp_host
    CATL_MAIL_FROM=发件邮箱（默认同 CATL_SMTP_USER）
    CATL_LLM_API_KEY / CATL_LLM_BASE_URL / CATL_LLM_MODEL（默认复用 ~/.claude/settings.json）

邮件发送失败不会影响归档结果 —— 只记录 warning 并写入 last_run.json 的 email 字段。
"""

import html as html_lib
import json
import logging
import os
import smtplib
import ssl
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

import requests

from .config import repo_root
from .models import (
    CATEGORY_ANNOUNCEMENT,
    CATEGORY_ORDER,
)

log = logging.getLogger(__name__)

DEFAULT_CREDENTIALS_FILE = "~/.config/catl-digest/mail.env"
DEFAULT_SUBJECT_PREFIX = "【宁德时代研报】"


# --------------------------------------------------------------------------
# 凭据读取
# --------------------------------------------------------------------------

def credentials_path(cfg):
    raw = (cfg.get("email") or {}).get("credentials_file") or DEFAULT_CREDENTIALS_FILE
    path = Path(os.path.expanduser(raw))
    if not path.is_absolute():
        path = repo_root() / path
    return path


def _parse_env_file(path):
    """读取 KEY=VALUE 格式的文件；忽略空行、注释与 export 前缀。"""
    data = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return data
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        data[key.strip()] = value
    return data


def load_credentials(cfg):
    """合并「mail.env 文件」与「进程环境变量」，文件优先。"""
    creds = {}
    for key in ("CATL_SMTP_HOST", "CATL_SMTP_PORT", "CATL_SMTP_USER",
                "CATL_SMTP_PASS", "CATL_MAIL_FROM", "CATL_MAIL_TO",
                "CATL_LLM_API_KEY", "CATL_LLM_BASE_URL", "CATL_LLM_MODEL"):
        if os.environ.get(key):
            creds[key] = os.environ[key]
    creds.update(_parse_env_file(credentials_path(cfg)))
    return creds


def _mail_settings(cfg, creds):
    """返回 SMTP 配置；缺少必填项时返回 None。"""
    ecfg = cfg.get("email") or {}
    user = creds.get("CATL_SMTP_USER") or ""
    password = creds.get("CATL_SMTP_PASS") or ""
    to_raw = creds.get("CATL_MAIL_TO") or ""
    if not user or not password or not to_raw:
        return None
    recipients = [x.strip() for x in to_raw.replace(";", ",").split(",") if x.strip()]
    if not recipients:
        return None
    try:
        port = int(creds.get("CATL_SMTP_PORT") or ecfg.get("smtp_port") or 465)
    except ValueError:
        port = 465
    return {
        "host": creds.get("CATL_SMTP_HOST") or ecfg.get("smtp_host") or "smtp.qq.com",
        "port": port,
        "use_ssl": bool(ecfg.get("use_ssl", True)),
        "user": user,
        "password": password,
        "sender": creds.get("CATL_MAIL_FROM") or user,
        "recipients": recipients,
    }


# --------------------------------------------------------------------------
# AI 要点总结（DeepSeek，Anthropic 兼容接口）
# --------------------------------------------------------------------------

def _llm_config(cfg, creds):
    """API key / base / model：mail.env > 环境变量 > ~/.claude/settings.json。"""
    acfg = (cfg.get("email") or {}).get("ai_summary") or {}
    key = creds.get("CATL_LLM_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or ""
    base = creds.get("CATL_LLM_BASE_URL") or os.environ.get("ANTHROPIC_BASE_URL") or ""
    model = creds.get("CATL_LLM_MODEL") or acfg.get("model") or "deepseek-chat"
    if not key or not base:
        try:
            claude_env = json.loads(
                (Path.home() / ".claude/settings.json").read_text(encoding="utf-8")).get("env", {})
            key = key or claude_env.get("ANTHROPIC_AUTH_TOKEN", "")
            base = base or claude_env.get("ANTHROPIC_BASE_URL", "")
        except Exception:
            pass
    return key, base.rstrip("/"), model


def _digest_items_text(records, max_items=100):
    grouped = {}
    for record in records:
        grouped.setdefault(record.category, []).append(record)
    lines = []
    for category in CATEGORY_ORDER:
        items = grouped.get(category) or []
        if not items:
            continue
        lines.append("【%s】%d 条" % (category, len(items)))
        for record in items[:max_items]:
            extras = []
            if record.publisher:
                extras.append(record.publisher)
            if record.rating:
                extras.append("评级:" + record.rating)
            if record.category == CATEGORY_ANNOUNCEMENT and record.summary:
                extras.append(record.summary)
            suffix = ("（%s）" % "，".join(extras)) if extras else ""
            lines.append("- %s%s" % (record.title, suffix))
        if len(items) > max_items:
            lines.append("- …其余 %d 条" % (len(items) - max_items))
    return "\n".join(lines)


def build_ai_summary(cfg, creds, day_iso, records):
    """生成要点总结文本；任何失败都返回 None（邮件仍会发出，只是没有这一段）。"""
    acfg = (cfg.get("email") or {}).get("ai_summary") or {}
    if not acfg.get("enabled", True):
        return None
    key, base, model = _llm_config(cfg, creds)
    if not key or not base:
        log.warning("AI 摘要跳过：未找到可用的 LLM API 配置")
        return None

    if not records:
        prompt = ("%s 这一期没有新增的研报、公告或新闻。"
                  "请用一句简短的中文说明即可，不要编造任何内容。" % day_iso)
    else:
        items = _digest_items_text(records)
        prompt = (
            "你是证券研究助理。以下是「宁德时代 300750」在 %s 这一期新归档的内容清单"
            "（标题与元数据来自东方财富）。\n\n%s\n\n"
            "请用中文写一段 150-300 字的要点总结：先概括电池/新能源行业研报的主要观点与"
            "评级、目标价变化，再概括公司公告与值得关注的新闻。严格基于上面的清单，"
            "不要编造清单中没有的信息。" % (day_iso, items))

    try:
        resp = requests.post(
            base + "/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json={"model": model, "max_tokens": 800,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=90,
        )
        resp.raise_for_status()
        data = resp.json()
        parts = [b.get("text", "") for b in (data.get("content") or [])
                 if isinstance(b, dict) and b.get("type") == "text"]
        text = "".join(parts).strip()
        return text or None
    except Exception as exc:
        log.warning("AI 要点总结生成失败（不影响邮件发送）: %s", exc)
        return None


# --------------------------------------------------------------------------
# 邮件内容渲染
# --------------------------------------------------------------------------

def _group(records):
    grouped = {}
    for record in records:
        grouped.setdefault(record.category, []).append(record)
    return grouped


def _counts_text(counts):
    if not counts:
        return "无"
    return " · ".join("%s %d" % (c, counts[c]) for c in CATEGORY_ORDER if counts.get(c))


def _item_line_text(record):
    extras = []
    if record.publisher:
        extras.append(record.publisher)
    if record.rating:
        extras.append("评级 " + record.rating)
    if record.authors:
        extras.append(", ".join(record.authors))
    if record.category == CATEGORY_ANNOUNCEMENT and record.summary:
        extras.append(record.summary)
    date = record.published_date or ""
    bits = " | ".join(x for x in [date] + extras if x)
    return bits


def render_digest(day_iso, records, meta, cfg):
    """返回 (subject, text_body, html_body)。"""
    ecfg = cfg.get("email") or {}
    prefix = ecfg.get("subject_prefix") or DEFAULT_SUBJECT_PREFIX
    display = cfg.get("display_name", "")
    ticker = cfg.get("ticker", "")
    max_items = int(ecfg.get("max_list_items", 20))
    grouped = _group(records)
    total = len(records)

    failed = bool(meta.get("failures"))
    if total:
        subject = "%s %s 周报 · 新增 %d 条" % (prefix, day_iso, total)
    else:
        subject = "%s %s 周报 · 无新增" % (prefix, day_iso)
    if failed:
        subject += "（部分数据源失败）"

    ai_text = meta.get("ai_summary") or ""

    # ---------------- 纯文本 ----------------
    lines = ["%s %s 研报归档 · %s" % (display, ticker, day_iso), ""]
    if ai_text:
        lines += ["【要点总结】", ai_text, ""]
    lines += ["【本期概览】"]
    lines.append("- 新增: %s（共 %d 条）" % (_counts_text(meta.get("counts") or {}), total))
    lines.append("- 抓取: %d 条，其中已归档跳过 %d 条" % (
        int(meta.get("fetched") or 0), int(meta.get("skipped") or 0)))
    lines.append("- PDF: %s" % meta.get("pdf_text", "无"))
    lines.append("- 数据源: %s" % meta.get("sources_text", ""))
    if failed:
        lines.append("- 失败: %s" % "; ".join(meta.get("failures") or []))
    lines.append("- 累计归档: %d 条" % int(meta.get("index_total") or 0))
    lines.append("")

    if total:
        for category in CATEGORY_ORDER:
            items = grouped.get(category) or []
            if not items:
                continue
            lines.append("【%s】(%d)" % (category, len(items)))
            for idx, record in enumerate(items[:max_items], 1):
                lines.append("%d. %s" % (idx, record.title))
                bits = _item_line_text(record)
                if bits:
                    lines.append("   %s" % bits)
                if record.url_html:
                    lines.append("   %s" % record.url_html)
            if len(items) > max_items:
                lines.append("   …其余 %d 条见索引页" % (len(items) - max_items))
            lines.append("")
    else:
        lines += ["本期没有新增内容。", ""]

    lines.append("归档: %s" % meta.get("markdown_path", ""))
    lines.append("索引页: %s" % meta.get("index_path", ""))
    text_body = "\n".join(lines)

    # ---------------- HTML ----------------
    def esc(v):
        return html_lib.escape(str(v or ""), quote=True)

    parts = ['<div style="font-family:-apple-system,PingFang SC,Microsoft YaHei,sans-serif;'
             'max-width:760px;margin:0 auto;color:#1f2328;font-size:14px;line-height:1.6">']
    parts.append('<h2 style="font-size:20px;margin:0 0 12px">%s %s 研报归档 · %s</h2>'
                 % (esc(display), esc(ticker), esc(day_iso)))
    if ai_text:
        parts.append('<div style="background:#f0f6ff;border-left:4px solid #2563eb;'
                     'padding:10px 14px;margin:12px 0;border-radius:6px">'
                     '<b>要点总结</b><br>%s</div>'
                     % esc(ai_text).replace("\n", "<br>"))

    parts.append('<table style="border-collapse:collapse;width:100%%;margin:12px 0;font-size:13px">')
    rows = [
        ("新增", "%s（共 %d 条）" % (_counts_text(meta.get("counts") or {}), total)),
        ("抓取", "%d 条，已归档跳过 %d 条" % (
            int(meta.get("fetched") or 0), int(meta.get("skipped") or 0))),
        ("PDF", meta.get("pdf_text", "无")),
        ("数据源", meta.get("sources_text", "")),
    ]
    if failed:
        rows.append(("失败", "; ".join(meta.get("failures") or [])))
    rows.append(("累计归档", "%d 条" % int(meta.get("index_total") or 0)))
    for k, v in rows:
        parts.append('<tr><td style="padding:4px 10px;color:#6b7280;white-space:nowrap">%s</td>'
                     '<td style="padding:4px 10px">%s</td></tr>' % (esc(k), esc(v)))
    parts.append('</table>')

    if total:
        for category in CATEGORY_ORDER:
            items = grouped.get(category) or []
            if not items:
                continue
            parts.append('<h3 style="font-size:15px;margin:18px 0 8px;'
                         'border-bottom:1px solid #e3e6ea;padding-bottom:4px">%s (%d)</h3>'
                         % (esc(category), len(items)))
            parts.append('<ol style="padding-left:20px;margin:0">')
            for record in items[:max_items]:
                title = esc(record.title)
                if record.url_html:
                    title = '<a href="%s" style="color:#2563eb;text-decoration:none">%s</a>' % (
                        esc(record.url_html), title)
                bits = _item_line_text(record)
                parts.append('<li style="margin-bottom:6px">%s%s</li>' % (
                    title,
                    ('<div style="color:#6b7280;font-size:12px">%s</div>' % esc(bits)) if bits else ""))
            parts.append('</ol>')
            if len(items) > max_items:
                parts.append('<p style="color:#6b7280;font-size:12px">…其余 %d 条见索引页</p>'
                             % (len(items) - max_items))
    else:
        parts.append('<p style="color:#6b7280">本期没有新增内容。</p>')

    parts.append('<hr style="border:none;border-top:1px solid #e3e6ea;margin:20px 0">')
    parts.append('<p style="color:#6b7280;font-size:12px;word-break:break-all">'
                 '归档: %s<br>索引页: %s</p>' % (
                     esc(meta.get("markdown_path", "")), esc(meta.get("index_path", ""))))
    parts.append('</div>')
    html_body = "\n".join(parts)

    return subject, text_body, html_body


# --------------------------------------------------------------------------
# SMTP 发送
# --------------------------------------------------------------------------

def _send_smtp(settings, subject, text_body, html_body):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header("宁德时代研报归档", "utf-8")), settings["sender"]))
    msg["To"] = ", ".join(settings["recipients"])
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="catl-digest.local")
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    context = ssl.create_default_context()
    if settings["use_ssl"]:
        with smtplib.SMTP_SSL(settings["host"], settings["port"],
                              timeout=45, context=context) as server:
            server.login(settings["user"], settings["password"])
            server.sendmail(settings["sender"], settings["recipients"], msg.as_string())
    else:
        with smtplib.SMTP(settings["host"], settings["port"], timeout=45) as server:
            server.starttls(context=context)
            server.login(settings["user"], settings["password"])
            server.sendmail(settings["sender"], settings["recipients"], msg.as_string())


def send_digest(cfg, day_iso, records, meta):
    """组装并发送当期的汇总邮件。永不抛异常 —— 返回结果字典。"""
    ecfg = cfg.get("email") or {}
    if not ecfg.get("enabled", True):
        return {"enabled": False}

    try:
        creds = load_credentials(cfg)
        settings = _mail_settings(cfg, creds)
        if not settings:
            msg = ("邮件未配置：请在 %s 中填写 CATL_SMTP_USER、CATL_SMTP_PASS、CATL_MAIL_TO"
                   % credentials_path(cfg))
            log.warning(msg)
            return {"sent": False, "error": msg}

        ai_text = None
        if (ecfg.get("ai_summary") or {}).get("enabled", True):
            ai_text = build_ai_summary(cfg, creds, day_iso, records)
        meta = dict(meta)
        meta["ai_summary"] = ai_text

        subject, text_body, html_body = render_digest(day_iso, records, meta, cfg)
        _send_smtp(settings, subject, text_body, html_body)
        log.info("邮件已发送至 %s：%s", ", ".join(settings["recipients"]), subject)
        return {"sent": True, "to": settings["recipients"], "subject": subject,
                "ai_summary": bool(ai_text)}
    except Exception as exc:
        log.warning("邮件发送失败（不影响归档）: %s", exc)
        return {"sent": False, "error": str(exc)[:300]}
