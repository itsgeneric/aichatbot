"""Minimal client for any OpenAI-compatible chat API (Together AI by default), with streaming."""
from __future__ import annotations

import json
import os
from typing import AsyncIterator

import httpx

BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.together.xyz/v1").rstrip("/")
API_KEY = os.environ.get("LLM_API_KEY") or os.environ.get("TOGETHER_API_KEY", "")
MODEL = os.environ.get("LLM_MODEL", "meta-llama/Llama-3.3-70B-Instruct-Turbo")
TIMEOUT = httpx.Timeout(60.0, connect=10.0)


def available() -> bool:
    return bool(API_KEY)


def _headers() -> dict:
    return {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}


async def complete(messages: list[dict], *, max_tokens: int = 500, temperature: float = 0.2, json_mode: bool = False) -> str:
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": temperature}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        r = await c.post(f"{BASE_URL}/chat/completions", headers=_headers(), json=body)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"] or ""


async def stream(messages: list[dict], *, max_tokens: int = 900, temperature: float = 0.3) -> AsyncIterator[str]:
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": temperature, "stream": True}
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
                if delta:
                    yield delta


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
