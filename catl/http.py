"""HTTP 层：会话、JSONP 剥离、UTF-8 解码、超时与重试退避。

本文件是整个工具正确性陷阱最集中的地方，两点务必留意：

1. **必须用 ``resp.content.decode("utf-8")``，不能碰 ``resp.text``。**
   东方财富的新闻接口返回 ``text/javascript``、部分 JSON 接口不带 charset，
   requests 会按 HTTP/1.1 默认的 ISO-8859-1 解码，把「宁德时代」变成乱码。
2. **裸 User-Agent 会被拒**，必须伪装成桌面 Chrome。
"""

import json
import logging
import random
import re
import time

import requests

log = logging.getLogger(__name__)

JSONP_RE = re.compile(r"^\s*[A-Za-z_$][\w$]*\((.*)\)\s*;?\s*$", re.S)

DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


class SourceFetchError(RuntimeError):
    """某个数据源抓取失败（重试耗尽或不可重试的 HTTP 错误）。"""


def build_session():
    """所有请求共用一个 Session，以复用 keep-alive 连接（对上游更友好）。"""
    session = requests.Session()
    session.headers.update({
        "User-Agent": DESKTOP_UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept": "*/*",
    })
    return session


def strip_jsonp(text):
    """剥掉 JSONP 包装：``cb({...})`` -> ``{...}``。

    有的接口（如公告）返回的是**裸 JSON**，必须先原样放行 —— 否则兜底的
    「首个 ( 到末个 )」切片会把正文里带括号的内容（例如标题中的「(300750)」）
    一起切掉，产出无法解析的垃圾。
    """
    if text is None:
        return ""
    text = text.strip()
    if text.startswith("{") or text.startswith("["):
        return text
    match = JSONP_RE.match(text)
    if match:
        return match.group(1).strip()
    # 到这里才可能是带分号/换行的 JSONP，做切片兜底
    start = text.find("(")
    end = text.rfind(")")
    if start != -1 and end != -1 and end > start:
        return text[start + 1:end].strip()
    return text


def _decode(resp):
    """按 UTF-8 解码；个别老接口是 GBK，做一次兜底。"""
    raw = resp.content
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("gbk")
        except UnicodeDecodeError:
            log.warning("响应既非 UTF-8 也非 GBK，改用替换模式解码: %s", resp.url)
            return raw.decode("utf-8", errors="replace")


def _backoff(attempt, resp=None):
    """指数退避 + 抖动；若上游给了 Retry-After 则尊重它（上限 30s）。"""
    delay = (1.5 ** attempt) + random.uniform(0.0, 0.5)
    if resp is not None:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                delay = max(delay, min(float(retry_after), 30.0))
            except (TypeError, ValueError):
                pass
    time.sleep(delay)


def _request(session, url, hcfg, params=None, headers=None, stream=False):
    """带重试的 GET。

    仅重试连接错误 / 超时 / 429 / 5xx；其余 4xx 立即失败（重试没有意义）。
    """
    timeout = (hcfg.get("timeout_connect", 5), hcfg.get("timeout_read", 20))
    retries = int(hcfg.get("retries", 3))
    last_exc = None

    for attempt in range(1, retries + 1):
        try:
            resp = session.get(url, params=params, headers=headers,
                               timeout=timeout, stream=stream)
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_exc = exc
            log.warning("请求失败(第 %d/%d 次) %s: %s", attempt, retries, url, exc)
            if attempt < retries:
                _backoff(attempt)
            continue

        if resp.status_code == 429 or 500 <= resp.status_code < 600:
            last_exc = requests.HTTPError("HTTP %d" % resp.status_code, response=resp)
            log.warning("上游返回 %d(第 %d/%d 次) %s", resp.status_code, attempt, retries, url)
            resp.close()
            if attempt < retries:
                _backoff(attempt, resp)
            continue

        if resp.status_code >= 400:
            resp.close()
            raise SourceFetchError("HTTP %d: %s" % (resp.status_code, url))

        return resp

    raise SourceFetchError("重试 %d 次后仍失败: %s (%s)" % (retries, url, last_exc))


def get_json(session, url, hcfg, params=None, headers=None):
    """GET 一个可能带 JSONP 包装的 JSON 接口，返回解析后的 dict/list。"""
    resp = _request(session, url, hcfg, params=params, headers=headers)
    try:
        body = _decode(resp)
    finally:
        resp.close()
    payload = strip_jsonp(body)
    try:
        return json.loads(payload)
    except json.JSONDecodeError as exc:
        raise SourceFetchError("响应不是合法 JSON: %s (%s) 片段=%r"
                               % (url, exc, body[:200]))


def open_stream(session, url, hcfg, params=None, headers=None):
    """返回一个尚未读取的流式响应（供 PDF 下载用），调用方负责 close()。"""
    return _request(session, url, hcfg, params=params, headers=headers, stream=True)


def polite_sleep(hcfg):
    """两次上游请求之间的抖动延时，避免对东方财富造成突发压力。"""
    low = float(hcfg.get("min_delay", 0.4))
    high = float(hcfg.get("max_delay", 1.2))
    if high <= 0:
        return
    if low > high:
        low, high = high, low
    time.sleep(random.uniform(low, high))
