#!/usr/bin/env python3
"""把 eval/report.md 转成排版好的 PDF（HTML + 本机 Chrome headless 打印）。

用法：
    python -I scripts/md_to_pdf.py
输出：
    eval/report.html
    eval/report.pdf
"""
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import markdown

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]

CSS = r"""
@page {
  size: A4;
  margin: 15mm 12mm 15mm 12mm;
}
* { box-sizing: border-box; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body {
  margin: 0;
  color: #0f172a;
  background: #ffffff;
  font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB",
               "Microsoft YaHei", "Heiti SC", sans-serif;
  font-size: 10pt;
  line-height: 1.68;
}
h1 {
  margin: 0 0 12px;
  padding-bottom: 10px;
  border-bottom: 2.5px solid #1d4ed8;
  font-size: 22pt;
  letter-spacing: .4px;
  color: #0f172a;
}
h2 {
  margin: 22px 0 9px;
  padding: 6px 0 5px 10px;
  border-left: 4px solid #2563eb;
  border-bottom: 1px solid #dbe4f0;
  background: #f4f7fc;
  font-size: 14.5pt;
  color: #16326b;
  break-after: avoid;
  page-break-after: avoid;
}
h3 {
  margin: 16px 0 7px;
  padding-bottom: 4px;
  border-bottom: 1px dashed #cbd5e1;
  font-size: 11.8pt;
  color: #1e3a8a;
  break-after: avoid;
  page-break-after: avoid;
}
p { margin: 6px 0; text-align: justify; }
ul, ol { margin: 5px 0 8px; padding-left: 21px; }
li { margin: 3px 0; }
strong { color: #0b1b3a; }
code {
  font-family: "SF Mono", Menlo, Consolas, "Courier New", monospace;
  font-size: 8.7pt;
  background: #f1f5f9;
  border: 1px solid #e2e8f0;
  border-radius: 3px;
  padding: 0 3px;
  overflow-wrap: anywhere;
}
blockquote {
  margin: 9px 0;
  padding: 7px 12px;
  border-left: 3px solid #93c5fd;
  background: #f8fbff;
  color: #334155;
}
blockquote p { margin: 2px 0; }
table {
  width: 100%;
  border-collapse: collapse;
  margin: 9px 0 13px;
  font-size: 8.4pt;
  line-height: 1.5;
  table-layout: auto;
}
thead { display: table-header-group; }
tr { break-inside: avoid; page-break-inside: avoid; }
th, td {
  border: 0.6px solid #cbd5e1;
  padding: 4px 5px;
  vertical-align: top;
  text-align: left;
  overflow-wrap: anywhere;
  word-break: break-word;
}
th {
  background: #eaf1fb;
  color: #15306a;
  font-weight: 700;
}
tbody tr:nth-child(even) td { background: #fbfdff; }
/* 总览表（7 列） */
table.overview { table-layout: fixed; }
table.overview th:nth-child(1) { width: 7%; }
table.overview th:nth-child(2) { width: 15%; }
table.overview th:nth-child(3) { width: 15%; }
table.overview th:nth-child(4) { width: 13%; }
table.overview th:nth-child(5) { width: 13%; }
table.overview th:nth-child(6) { width: 12%; }
table.overview th:nth-child(7) { width: 12%; }
/* 逐题召回块表（10 列） */
table.chunks { table-layout: fixed; font-size: 7.6pt; }
table.chunks th:nth-child(1) { width: 3.5%; }
table.chunks th:nth-child(2) { width: 14.5%; }
table.chunks th:nth-child(3) { width: 7.5%; }
table.chunks th:nth-child(4) { width: 4.5%; }
table.chunks th:nth-child(5) { width: 13%; }
table.chunks th:nth-child(6) { width: 5%; }
table.chunks th:nth-child(7) { width: 7.5%; }
table.chunks th:nth-child(8) { width: 10.5%; }
table.chunks th:nth-child(9) { width: 10.5%; }
table.chunks th:nth-child(10) { width: 23%; }
table.chunks th:nth-child(4),
table.chunks td:nth-child(4) { white-space: nowrap; }
table.chunks td:nth-child(2) code { font-size: 6.9pt; padding: 0; border: none; background: transparent; }
table.chunks td:nth-child(10) { color: #475569; }
pre {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 5px;
  padding: 8px 10px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 8.5pt;
}
a { color: #1d4ed8; text-decoration: none; }
"""


def classify_tables(html):
    def repl(m):
        table = m.group(0)
        thead = table.split("</thead>", 1)[0] if "</thead>" in table else table
        n_th = thead.count("<th")
        cls = "chunks" if n_th >= 9 else ("overview" if n_th == 7 else "")
        if cls:
            table = table.replace("<table>", f'<table class="{cls}">', 1)
        return table

    return re.sub(r"<table>.*?</table>", repl, html, flags=re.S)


def find_chrome():
    for p in CHROME_CANDIDATES:
        if Path(p).exists():
            return p
    found = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    return found


def normalize_lists(md_text):
    """在紧贴段落的无序列表前补空行，避免 Markdown 把 '- xxx' 合并进段落。"""
    lines = md_text.splitlines()
    out = []
    in_fence = False
    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
        if (not in_fence and re.match(r"^[-*]\s+\S", line) and out and out[-1].strip()
                and not re.match(r"^\s*[-*]\s+", out[-1])
                and not out[-1].lstrip().startswith("|")
                and not re.match(r"^\d+[.、]\s", out[-1].lstrip())):
            out.append("")
        out.append(line)
    return "\n".join(out) + "\n"


def main():
    md_path = config.EVAL_DIR / "report.md"
    html_path = config.EVAL_DIR / "report.html"
    pdf_path = config.EVAL_DIR / "report.pdf"
    md_text = normalize_lists(md_path.read_text(encoding="utf-8"))

    body = markdown.markdown(
        md_text,
        extensions=["tables", "sane_lists", "fenced_code"],
        output_format="html5",
    )
    body = classify_tables(body)
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>半导体年报 RAG 评测报告</title>
<style>{CSS}</style>
</head>
<body>
{body}
</body>
</html>
"""
    html_path.write_text(html, encoding="utf-8")
    print(f"HTML 已生成：{html_path}")

    chrome = find_chrome()
    if not chrome:
        print("未找到 Chrome/Chromium，仅生成 HTML；可用浏览器打开 HTML 后打印为 PDF。")
        return 0

    pdf_path.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="semi_rag_chrome_") as profile:
        cmd = [
            chrome,
            "--headless=new",
            "--disable-gpu",
            f"--user-data-dir={profile}",
            "--no-pdf-header-footer",
            "--print-to-pdf=" + str(pdf_path),
            "--virtual-time-budget=5000",
            html_path.as_uri(),
        ]
        # 部分 macOS Chrome 版本写完 PDF 后进程不退出，因此以“PDF 文件出现且大小稳定”为准，
        # 稳定后主动结束整个 Chrome 进程组。
        proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.time() + 120
        last_size, stable_since = -1, None
        try:
            while time.time() < deadline:
                if pdf_path.exists():
                    size = pdf_path.stat().st_size
                    if size > 0 and size == last_size:
                        if stable_since is None:
                            stable_since = time.time()
                        elif time.time() - stable_since >= 1.0:
                            break
                    else:
                        last_size, stable_since = size, None
                if proc.poll() is not None and pdf_path.exists():
                    break
                time.sleep(0.3)
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    proc.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except Exception:  # noqa: BLE001
                        pass

    if not pdf_path.exists() or pdf_path.stat().st_size < 10_000:
        print("Chrome 打印失败：未生成有效 PDF")
        return 1
    print(f"PDF 已生成：{pdf_path}（{pdf_path.stat().st_size / 1024:.0f} KB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
