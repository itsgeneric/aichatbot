"""Minimal client for any OpenAI-compatible chat API (Together AI by default), with streaming.

Works with reasoning ("thinking") models too: LLM_EXTRA adds provider options to every request
(for example {"reasoning": {"enabled": false}}), LLM_MIN_TOKENS raises short token budgets, and any
<think>...</think> text in the answer is removed.
"""
from __future__ import annotations

import json
import os
import re
from typing import AsyncIterator

import httpx

BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.together.xyz/v1").rstrip("/")
API_KEY = os.environ.get("LLM_API_KEY") or os.environ.get("TOGETHER_API_KEY", "")
MODEL = os.environ.get("LLM_MODEL", "deepseek-ai/DeepSeek-V4.1-Flash-1017")
try:
    EXTRA = json.loads(os.environ.get("LLM_EXTRA", "") or "{}")
except json.JSONDecodeError:
    EXTRA = {}
MIN_TOKENS = int(os.environ.get("LLM_MIN_TOKENS", "0") or 0)
TIMEOUT = httpx.Timeout(120.0, connect=10.0)
THINK = re.compile(r"<think>.*?</think>", re.S)


def available() -> bool:
    return bool(API_KEY)


def _headers() -> dict:
    return {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}


def _body(messages: list[dict], max_tokens: int, temperature: float, **kw) -> dict:
    body = {"model": MODEL, "messages": messages, "max_tokens": max(max_tokens, MIN_TOKENS), "temperature": temperature, **kw}
    body.update(EXTRA)
    return body


def strip_thinking(text: str) -> str:
    text = THINK.sub("", text or "")
    if "</think>" in text:  # opening tag was cut off or sent separately
        text = text.split("</think>", 1)[1]
    return text.strip()


async def complete(messages: list[dict], *, max_tokens: int = 500, temperature: float = 0.2, json_mode: bool = False) -> str:
    body = _body(messages, max_tokens, temperature)
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        r = await c.post(f"{BASE_URL}/chat/completions", headers=_headers(), json=body)
        r.raise_for_status()
        return strip_thinking(r.json()["choices"][0]["message"].get("content") or "")


async def stream(messages: list[dict], *, max_tokens: int = 900, temperature: float = 0.3) -> AsyncIterator[str]:
    body = _body(messages, max_tokens, temperature, stream=True)
    state, buf = "start", ""  # start -> (think ->) out
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        async with c.stream("POST", f"{BASE_URL}/chat/completions", headers=_headers(), json=body) as r:
            if r.status_code >= 400:
                await r.aread()
                raise httpx.HTTPStatusError(f"LLM API returned {r.status_code}", request=r.request, response=r)
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    delta = json.loads(data)["choices"][0].get("delta", {}).get("content")
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue
                if not delta:
                    continue
                if state == "out":
                    yield delta
                    continue
                buf += delta
                if state == "start":
                    head = buf.lstrip()
                    if not head or ("<think>".startswith(head) and len(head) < 7):
                        continue  # not enough text yet to tell
                    if head.startswith("<think>"):
                        state = "think"
                    else:
                        state = "out"
                        yield buf
                        buf = ""
                        continue
                if state == "think" and "</think>" in buf:
                    rest = buf.split("</think>", 1)[1].lstrip()
                    state, buf = "out", ""
                    if rest:
                        yield rest
    if state == "start" and buf.strip():
        yield buf


def parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        return {}
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}
