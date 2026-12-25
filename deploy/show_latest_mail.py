#!/usr/bin/env python3
"""读取邮箱里最新一封归档邮件，渲染成本地 HTML 并用浏览器打开。

用于演示 / 自查：确认刚发出的汇总邮件长什么样。

    python3 deploy/show_latest_mail.py            # 生成并打开
    python3 deploy/show_latest_mail.py --no-open  # 只生成，不打开

凭据复用 ~/.config/catl-digest/mail.env。
"""

import argparse
import email
import imaplib
import os
import ssl
import sys
from email.header import decode_header, make_header
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from catl import mailer                      # noqa: E402
from catl.config import load_config          # noqa: E402


def _decode(value):
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _extract_html(msg):
    html_part, text_part = None, None
    for part in msg.walk():
        ctype = part.get_content_type()
        if part.get_content_maintype() == "multipart":
            continue
        payload = part.get_payload(decode=True) or b""
        charset = part.get_content_charset() or "utf-8"
        body = payload.decode(charset, errors="replace")
        if ctype == "text/html":
            html_part = body
        elif ctype == "text/plain":
            text_part = body
    return html_part, text_part


def fetch_latest(prefix):
    cfg = load_config()
    creds = mailer.load_credentials(cfg)
    user = creds.get("CATL_SMTP_USER")
    password = creds.get("CATL_SMTP_PASS")
    host = creds.get("CATL_IMAP_HOST") or "imap.exmail.qq.com"
    if not user or not password:
        raise RuntimeError("mail.env 缺少 CATL_SMTP_USER / CATL_SMTP_PASS")

    imap = imaplib.IMAP4_SSL(host, 993, ssl_context=ssl.create_default_context(), timeout=30)
    try:
        imap.login(user, password)
        imap.select("INBOX", readonly=True)
        typ, data = imap.search(None, "FROM", '"%s"' % user)
        ids = (data[0] or b"").split()
        if not ids:
            raise RuntimeError("收件箱里没有找到自己发出的邮件")
        for uid in reversed(ids[-30:]):           # 从最新往回找
            typ, raw = imap.fetch(uid, "(BODY.PEEK[])")
            if not raw or not raw[0] or not isinstance(raw[0], tuple):
                continue
            msg = email.message_from_bytes(raw[0][1])
            subject = _decode(msg.get("Subject"))
            if subject.startswith(prefix):
                return msg, subject
        raise RuntimeError("最近 30 封自发邮件里没有找到前缀为 %r 的归档邮件" % prefix)
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def render_preview(msg, subject, out_path):
    html_body, text_body = _extract_html(msg)
    if not html_body:
        import html as h
        html_body = "<pre style='white-space:pre-wrap'>%s</pre>" % h.escape(text_body or "")
    meta_rows = [
        ("发件人", _decode(msg.get("From"))),
        ("收件人", _decode(msg.get("To"))),
        ("时间", _decode(msg.get("Date"))),
        ("主题", subject),
    ]
    rows = "".join(
        "<tr><td style='padding:3px 12px 3px 0;color:#6b7280;white-space:nowrap'>%s</td>"
        "<td style='padding:3px 0'>%s</td></tr>" % (k, v) for k, v in meta_rows)
    page = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>%(subject)s</title></head>
<body style="margin:0;background:#f6f7f9">
<div style="max-width:920px;margin:0 auto;padding:20px">
  <div style="color:#6b7280;font-size:12px;margin-bottom:10px">以下为邮箱中最新一封归档邮件的内容（IMAP 读取）</div>
  <div style="background:#fff;border:1px solid #e3e6ea;border-radius:8px;padding:14px 18px;margin-bottom:16px">
    <table style="border-collapse:collapse;font-size:13px">%(rows)s</table>
  </div>
  <div style="background:#fff;border:1px solid #e3e6ea;border-radius:8px;padding:18px 22px">
    %(body)s
  </div>
</div>
</body></html>""" % {"subject": subject, "rows": rows, "body": html_body}
    out_path.write_text(page, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--out", default=str(REPO_ROOT / "data" / "meta" / "latest_email.html"))
    args = ap.parse_args()

    cfg = load_config()
    prefix = (cfg.get("email") or {}).get("subject_prefix") or "【宁德时代研报】"
    msg, subject = fetch_latest(prefix)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    render_preview(msg, subject, out)
    print("已导出最新邮件预览: %s" % out)
    print("主题: %s" % subject)
    if not args.no_open:
        os.system('open "%s"' % str(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
