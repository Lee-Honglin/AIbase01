"""LLM 调用（兼容 Anthropic Messages 协议的 DeepSeek 端点），带无配置降级。"""
import json
import os
from pathlib import Path

import requests


def load_llm_config():
    key = os.environ.get("SEMI_RAG_LLM_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or ""
    base = os.environ.get("SEMI_RAG_LLM_BASE_URL") or os.environ.get("ANTHROPIC_BASE_URL") or ""
    model = os.environ.get("SEMI_RAG_LLM_MODEL") or "deepseek-chat"
    if not key or not base:
        try:
            env = json.loads(
                (Path.home() / ".claude/settings.json").read_text(encoding="utf-8")
            ).get("env", {})
            key = key or env.get("ANTHROPIC_AUTH_TOKEN", "")
            base = base or env.get("ANTHROPIC_BASE_URL", "")
            model = os.environ.get("SEMI_RAG_LLM_MODEL") or "deepseek-chat"
        except Exception:  # noqa: BLE001
            pass
    return key, base.rstrip("/"), model


def chat(system_prompt, user_prompt, max_tokens=1600, timeout=120):
    key, base, model = load_llm_config()
    if not key or not base:
        raise RuntimeError("未配置 LLM API（ANTHROPIC_AUTH_TOKEN / ANTHROPIC_BASE_URL）")
    resp = requests.post(
        base + "/v1/messages",
        headers={
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": max_tokens,
            "temperature": 0.1,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    parts = [
        b.get("text", "")
        for b in (data.get("content") or [])
        if isinstance(b, dict) and b.get("type") == "text"
    ]
    return "".join(parts).strip()
